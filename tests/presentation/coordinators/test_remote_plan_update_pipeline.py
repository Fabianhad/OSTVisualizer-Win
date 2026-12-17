import gc
import threading
import time
import unittest
import weakref

from PySide6 import QtCore, QtWidgets

from ost_visualizer.application.dtos.remote_projection_dtos import (
    ProjectionFailureCause,
)
from ost_visualizer.presentation.coordinators.remote_plan_update_pipeline import (
    PlanProjectionHooks,
    RemotePlanUpdatePipeline,
)

_PREPARED_VALUE = 6


_PIPELINE_LOGGER = (
    "ost_visualizer.presentation.coordinators.remote_plan_update_pipeline"
)


def _worker_start_failed() -> RuntimeError:
    return RuntimeError("worker start failed")


def _completion_failed() -> RuntimeError:
    return RuntimeError("completion failed")


def _prepare_failed() -> ValueError:
    return ValueError("prepare failed")


class _QueuedBridge:
    def __init__(self) -> None:
        self.callbacks = []

    def dispatch(self, callback, payload) -> None:
        self.callbacks.append((callback, payload))


class _ThreadPool:
    def __init__(self) -> None:
        self.threads = []

    def start(self, runnable) -> None:
        worker = threading.Thread(target=runnable.run)
        self.threads.append(worker)
        worker.start()

    def finish(self) -> None:
        for worker in self.threads:
            worker.join(timeout=2.0)


class _ManualThreadPool:
    def __init__(self) -> None:
        self.runnables = []

    def start(self, runnable) -> None:
        self.runnables.append(runnable)

    def run_next(self) -> None:
        self.runnables.pop(0).run()


class _FailingOnceThreadPool(_ThreadPool):
    def __init__(self) -> None:
        super().__init__()
        self._fail_next = True

    def start(self, runnable) -> None:
        if self._fail_next:
            self._fail_next = False
            raise _worker_start_failed()
        super().start(runnable)


class _BlockingFailingOnceThreadPool(_ThreadPool):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.start_count = 0

    def start(self, runnable) -> None:
        self.start_count += 1
        if self.start_count == 1:
            self.entered.set()
            self.release.wait(timeout=2.0)
            raise _worker_start_failed()
        super().start(runnable)


class RemotePlanUpdatePipelineTests(unittest.TestCase):
    def test_prepares_off_thread_and_applies_on_callback_thread(self) -> None:
        bridge = _QueuedBridge()
        pool = _ThreadPool()
        caller_thread = threading.get_ident()
        preparation_threads = []
        application_threads = []
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: (
                preparation_threads.append(threading.get_ident()) or value * 2
            ),
            apply=lambda value: (
                application_threads.append(threading.get_ident())
                or value == _PREPARED_VALUE
            ),
            is_current=lambda _request: True,
            coalesce=lambda previous, current: previous + current,
        )
        pipeline.submit(3, completed.append)
        pool.finish()
        self.assertEqual(application_threads, [])
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(len(preparation_threads), 1)
        self.assertNotEqual(preparation_threads[0], caller_thread)
        self.assertEqual(application_threads, [caller_thread])
        self.assertEqual(completed, [True])
        self.assertEqual(bridge.callbacks, [])

    def test_coalesces_pending_updates_without_losing_completion(self) -> None:
        bridge = _QueuedBridge()
        pool = _ThreadPool()
        started = threading.Event()
        release = threading.Event()
        prepared = []

        def prepare(value):
            prepared.append(value)
            if value == 1:
                started.set()
                release.wait(timeout=2.0)
            return value

        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=prepare,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda previous, current: previous + current,
        )
        pipeline.submit(1, lambda success: completed.append((1, success)))
        self.assertTrue(started.wait(timeout=1.0))
        pipeline.submit(2, lambda success: completed.append((2, success)))
        pipeline.submit(4, lambda success: completed.append((4, success)))
        release.set()
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(prepared, [1, 6])
        self.assertEqual(completed, [(1, True), (2, True), (4, True)])
        self.assertEqual(bridge.callbacks, [])

    def test_incompatible_pending_update_is_rejected_before_replacement(self) -> None:
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        current_context = {"value": "new"}
        completed = []
        applied = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda request: request,
            apply=lambda request: applied.append(request) or True,
            is_current=lambda request: request[0] == current_context["value"],
            coalesce=lambda previous, current: (
                current[0],
                previous[1] + current[1],
            ),
            can_coalesce=lambda previous, current: previous[0] == current[0],
        )
        pipeline.submit(
            ("in-flight", 1),
            lambda success: completed.append(("in-flight", success)),
        )
        pipeline.submit(("old", 2), lambda success: completed.append(("old", success)))
        pipeline.submit(("new", 4), lambda success: completed.append(("new", success)))
        self.assertEqual(completed, [("old", False)])
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(
            completed,
            [("old", False), ("in-flight", False), ("new", True)],
        )
        self.assertEqual(applied, [("new", 4)])

    def test_stale_result_is_not_applied_and_submit_after_cleanup_is_rejected(
        self,
    ) -> None:
        bridge = _QueuedBridge()
        pool = _ThreadPool()
        current = {"value": True}
        applied = []
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda value: applied.append(value) or True,
            is_current=lambda _request: current["value"],
            coalesce=lambda _previous, current_request: current_request,
        )
        pipeline.submit(1, completed.append)
        pool.finish()
        current["value"] = False
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(applied, [])
        self.assertEqual(completed, [False])
        pipeline.cleanup()
        pipeline.submit(2, completed.append)
        self.assertEqual(completed, [False, False])

    def test_compatible_pending_update_is_coalesced_when_can_coalesce_allows(
        self,
    ) -> None:
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        completed = []
        prepared = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda request: prepared.append(request) or request,
            apply=lambda _request: True,
            is_current=lambda _request: True,
            coalesce=lambda previous, current: (current[0], previous[1] + current[1]),
            can_coalesce=lambda previous, current: previous[0] == current[0],
        )
        pipeline.submit(("a", 1), lambda success: completed.append(("first", success)))
        pipeline.submit(("a", 2), lambda success: completed.append(("second", success)))
        pipeline.submit(("a", 4), lambda success: completed.append(("third", success)))
        self.assertEqual(completed, [])
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(prepared, [("a", 1), ("a", 6)])
        self.assertEqual(
            completed, [("first", True), ("second", True), ("third", True)]
        )

    def test_cleanup_rejects_in_flight_and_pending_and_ignores_late_result(
        self,
    ) -> None:
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        applied = []
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda value: applied.append(value) or True,
            is_current=lambda _request: True,
            coalesce=lambda previous, current: previous + current,
        )
        pipeline.submit(1, lambda success: completed.append((1, success)))
        pipeline.submit(2, lambda success: completed.append((2, success)))
        pool.run_next()
        self.assertEqual(completed, [])
        pipeline.cleanup()
        self.assertEqual(completed, [(1, False), (2, False)])
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        pipeline.cleanup()
        self.assertEqual(applied, [])
        self.assertEqual(completed, [(1, False), (2, False)])
        self.assertEqual(pool.runnables, [])

    def test_completion_cleanup_does_not_start_a_queued_worker(self) -> None:
        bridge = _QueuedBridge()
        pool = _ThreadPool()
        completed = []
        pipeline = None

        def first_completion(success):
            completed.append((1, success))
            pipeline.cleanup()

        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )
        pipeline.submit(1, first_completion)
        pipeline.submit(2, lambda success: completed.append((2, success)))
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(len(pool.threads), 1)
        self.assertEqual(completed, [(1, True), (2, False)])

    def test_completion_exception_does_not_drop_other_transactions(self) -> None:
        bridge = _QueuedBridge()
        pool = _ThreadPool()
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )

        def broken_completion(_success):
            raise _completion_failed()

        pipeline.submit(1, broken_completion)
        pipeline.submit(2, lambda success: completed.append((2, success)))
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            callback(payload)
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(completed, [(2, True)])

    def test_completion_exception_does_not_skip_coalesced_sibling_completions(
        self,
    ) -> None:
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda previous, current: previous + current,
        )

        def broken_completion(_success):
            raise _completion_failed()

        pipeline.submit(1, lambda success: completed.append((1, success)))
        pipeline.submit(2, broken_completion)
        pipeline.submit(4, lambda success: completed.append((4, success)))
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            callback(payload)
        self.assertEqual(completed, [(1, True), (4, True)])

    def test_worker_start_failure_rejects_submission_and_allows_retry(self) -> None:
        bridge = _QueuedBridge()
        pool = _FailingOnceThreadPool()
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            pipeline.submit(1, lambda success: completed.append((1, success)))
        self.assertEqual(completed, [(1, False)])
        pipeline.submit(2, lambda success: completed.append((2, success)))
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(completed, [(1, False), (2, True)])

    def test_start_failure_completion_cleanup_does_not_start_pending_work(self) -> None:
        bridge = _QueuedBridge()
        pool = _BlockingFailingOnceThreadPool()
        completed = []
        pipeline = None

        def first_completion(success):
            completed.append((1, success))
            pipeline.cleanup()

        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )
        submitter = threading.Thread(
            target=lambda: pipeline.submit(1, first_completion)
        )
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            submitter.start()
            self.assertTrue(pool.entered.wait(timeout=1.0))
            pipeline.submit(2, lambda success: completed.append((2, success)))
            pool.release.set()
            submitter.join(timeout=2.0)
        pool.finish()
        self.assertEqual(pool.start_count, 1)
        self.assertEqual(completed, [(1, False), (2, False)])

    def test_start_failure_starts_pending_submission_after_rejecting_failed_one(
        self,
    ) -> None:
        bridge = _QueuedBridge()
        pool = _BlockingFailingOnceThreadPool()
        completed = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=lambda value: value,
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )
        submitter = threading.Thread(
            target=lambda: pipeline.submit(
                1, lambda success: completed.append((1, success))
            )
        )
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            submitter.start()
            self.assertTrue(pool.entered.wait(timeout=1.0))
            pipeline.submit(2, lambda success: completed.append((2, success)))
            pool.release.set()
            submitter.join(timeout=2.0)
        pool.finish()
        self.assertEqual(pool.start_count, 2)
        self.assertEqual(completed, [(1, False)])
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(completed, [(1, False), (2, True)])

    def test_preparation_error_rejects_submission_without_applying(self) -> None:
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        applied = []
        completed = []

        def prepare(_request):
            raise _prepare_failed()

        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            thread_pool=pool,
            prepare=prepare,
            apply=lambda value: applied.append(value) or True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )
        pipeline.submit(1, lambda success: completed.append((1, success)))
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            callback(payload)
        self.assertEqual(applied, [])
        self.assertEqual(completed, [(1, False)])
        pipeline.submit(2, lambda success: completed.append((2, success)))
        self.assertEqual(len(pool.runnables), 1)

    def test_apply_failure_or_false_result_reports_unsuccessful_completion(
        self,
    ) -> None:
        for outcome in (False, RuntimeError("apply failed")):
            with self.subTest(outcome=outcome):
                bridge = _QueuedBridge()
                pool = _ManualThreadPool()
                completed = []

                def apply(_value, outcome=outcome):
                    if isinstance(outcome, Exception):
                        raise outcome
                    return outcome

                pipeline = RemotePlanUpdatePipeline(
                    callback_bridge=bridge,
                    thread_pool=pool,
                    prepare=lambda value: value,
                    apply=apply,
                    is_current=lambda _request: True,
                    coalesce=lambda _previous, current: current,
                )
                pipeline.submit(1, completed.append)
                pool.run_next()
                callback, payload = bridge.callbacks.pop(0)
                if isinstance(outcome, Exception):
                    with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
                        callback(payload)
                else:
                    callback(payload)
                self.assertEqual(completed, [False])
                pipeline.submit(2, completed.append)
                self.assertEqual(len(pool.runnables), 1)


class RemotePlanUpdatePipelineOrderingAndOwnershipTests(unittest.TestCase):
    def pipeline(self, bridge, pool, **overrides):
        options = {
            "callback_bridge": bridge,
            "thread_pool": pool,
            "prepare": lambda value: value,
            "apply": lambda _value: True,
            "is_current": lambda _request: True,
            "coalesce": lambda _previous, current: current,
        }
        options.update(overrides)
        return RemotePlanUpdatePipeline(**options)

    def deliver(self, bridge):
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)

    def test_default_thread_pool_is_the_global_pool_and_runs_the_preparation(self):
        bridge = _QueuedBridge()
        preparation_threads = []
        pipeline = RemotePlanUpdatePipeline(
            callback_bridge=bridge,
            prepare=lambda value: (
                preparation_threads.append(threading.get_ident()) or value
            ),
            apply=lambda _value: True,
            is_current=lambda _request: True,
            coalesce=lambda _previous, current: current,
        )
        self.assertIs(pipeline._thread_pool, QtCore.QThreadPool.globalInstance())
        completed = []
        pipeline.submit(1, completed.append)
        deadline = time.monotonic() + 5
        while not bridge.callbacks and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(len(bridge.callbacks), 1)
        self.assertNotEqual(preparation_threads, [threading.get_ident()])
        self.deliver(bridge)
        self.assertEqual(completed, [True])

    def test_coalescing_keeps_submission_order_in_both_callbacks(self):
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        asked = []
        prepared = []
        pipeline = self.pipeline(
            bridge,
            pool,
            prepare=lambda value: prepared.append(value) or value,
            coalesce=lambda previous, current: previous + current,
            can_coalesce=lambda previous, current: (
                asked.append((previous, current)) or True
            ),
        )
        for value in ("a", "b", "c", "d"):
            pipeline.submit(value, lambda _success: None)
        # "a" is in flight; "b", "c", "d" coalesce in the order they arrived.
        self.assertEqual(asked, [("b", "c"), ("bc", "d")])
        pool.run_next()
        self.deliver(bridge)
        pool.run_next()
        self.assertEqual(prepared, ["a", "bcd"])

    def test_a_duplicate_or_stale_delivery_never_completes_a_newer_submission(self):
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        applied = []
        completed = []
        pipeline = self.pipeline(
            bridge,
            pool,
            apply=lambda value: applied.append(value) or True,
        )
        pipeline.submit("first", lambda success: completed.append(("first", success)))
        pool.run_next()
        first_callback, first_payload = bridge.callbacks.pop(0)
        first_callback(first_payload)
        self.assertEqual(completed, [("first", True)])
        pipeline.submit("second", lambda success: completed.append(("second", success)))
        # The bridge delivers the first result a second time while the second
        # submission is in flight: it must be ignored.
        first_callback(first_payload)
        self.assertEqual(applied, ["first"])
        self.assertEqual(completed, [("first", True)])
        pool.run_next()
        self.deliver(bridge)
        self.assertEqual(applied, ["first", "second"])
        self.assertEqual(completed, [("first", True), ("second", True)])

    def test_cleanup_during_apply_completes_each_submission_exactly_once(self):
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        completed = []
        pipeline = None

        def apply(_value):
            pipeline.cleanup()
            return True

        pipeline = self.pipeline(bridge, pool, apply=apply)
        pipeline.submit(1, lambda success: completed.append((1, success)))
        pipeline.submit(2, lambda success: completed.append((2, success)))
        pool.run_next()
        self.deliver(bridge)
        self.assertEqual(completed, [(1, False), (2, False)])
        self.assertEqual(pool.runnables, [])

    def test_cleanup_while_a_worker_start_is_failing_completes_exactly_once(self):
        bridge = _QueuedBridge()
        pool = _BlockingFailingOnceThreadPool()
        completed = []
        pipeline = self.pipeline(bridge, pool)
        submitter = threading.Thread(
            target=lambda: pipeline.submit(
                1, lambda success: completed.append((1, success))
            )
        )
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            submitter.start()
            self.assertTrue(pool.entered.wait(timeout=1.0))
            pipeline.cleanup()
            pool.release.set()
            submitter.join(timeout=2.0)
        self.assertEqual(completed, [(1, False)])
        self.assertEqual(pool.start_count, 1)

    def test_cleanup_releases_the_completions_it_rejected(self):
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        pipeline = self.pipeline(bridge, pool)

        class Completion:
            def __init__(self):
                self.calls = []

            def __call__(self, success):
                self.calls.append(success)

        in_flight, pending = Completion(), Completion()
        in_flight_ref, pending_ref = weakref.ref(in_flight), weakref.ref(pending)
        calls = (in_flight.calls, pending.calls)
        pipeline.submit(1, in_flight)
        pipeline.submit(2, pending)
        pipeline.cleanup()
        self.assertEqual(calls, ([False], [False]))
        del in_flight, pending
        pool.runnables.clear()
        bridge.callbacks.clear()
        gc.collect()
        self.assertIsNone(in_flight_ref())
        self.assertIsNone(pending_ref())


class _HeldSurface:
    def __init__(self) -> None:
        self.blocked = False
        self.shown = False
        self.settled = {}
        self.marker = 0
        self.quiet = True
        self.applied = []
        self.apply_result = True
        self.apply_error = None
        self.causes = []
        self.retries = []

    def hooks(self) -> PlanProjectionHooks:
        return PlanProjectionHooks(
            blocked=lambda: self.blocked,
            shown=lambda _prepared: self.shown,
            settled=self.settled.get,
            marker=lambda: self.marker,
            quiet=lambda: self.quiet,
            apply_latest=self.apply_latest,
            note_failure=lambda request, cause: self.causes.append((request, cause)),
        )

    def apply_latest(self, request):
        if self.apply_error is not None:
            raise self.apply_error
        self.applied.append(request)
        return self.apply_result

    def schedule(self, _delay_ms, retry) -> None:
        self.retries.append(retry)

    def retry(self) -> None:
        pending, self.retries[:] = list(self.retries), []
        for retry in pending:
            retry()


class RemotePlanUpdatePipelineHeldProjectionTests(unittest.TestCase):
    def pipeline(self, surface, **overrides):
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()
        options = {
            "callback_bridge": bridge,
            "thread_pool": pool,
            "prepare": lambda value: value,
            "apply": lambda _value: True,
            "is_current": lambda _request: True,
            "coalesce": lambda previous, current: f"{previous}+{current}",
            "hooks": surface.hooks(),
            "retry_scheduler": surface.schedule,
            "retry_limit": 3,
        }
        options.update(overrides)
        return RemotePlanUpdatePipeline(**options), bridge, pool

    @staticmethod
    def run_all(bridge, pool) -> None:
        while pool.runnables or bridge.callbacks:
            if pool.runnables:
                pool.run_next()
            while bridge.callbacks:
                callback, payload = bridge.callbacks.pop(0)
                callback(payload)

    def test_a_superseded_submission_completes_with_the_pending_one(self):
        surface = _HeldSurface()
        stale = {"a"}
        pipeline, bridge, pool = self.pipeline(
            surface, is_current=lambda request: request not in stale
        )
        completed = []
        pipeline.submit("a", lambda ok: completed.append(("a", ok)))
        pipeline.submit("b", lambda ok: completed.append(("b", ok)))
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(completed, [])
        self.run_all(bridge, pool)
        self.assertEqual(completed, [("a", True), ("b", True)])
        self.assertEqual(surface.causes, [])

    def test_a_superseded_submission_without_a_successor_fails_superseded(self):
        surface = _HeldSurface()
        pipeline, bridge, pool = self.pipeline(
            surface, is_current=lambda _request: False
        )
        completed = []
        pipeline.submit("a", completed.append)
        self.run_all(bridge, pool)
        self.assertEqual(completed, [False])
        self.assertEqual(surface.causes, [("a", ProjectionFailureCause.SUPERSEDED)])

    def test_held_submissions_merge_and_apply_once_when_the_edit_ends(self):
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(surface)
        completed = []
        pipeline.submit("a", lambda ok: completed.append(("a", ok)))
        self.run_all(bridge, pool)
        pipeline.submit("b", lambda ok: completed.append(("b", ok)))
        self.run_all(bridge, pool)
        self.assertEqual((completed, len(surface.retries)), ([], 1))
        surface.blocked = False
        surface.retry()
        self.assertEqual(surface.applied, ["a+b"])
        self.assertEqual(completed, [("a", True), ("b", True)])
        surface.retry()
        self.assertEqual(surface.applied, ["a+b"])
        self.assertEqual(surface.retries, [])

    def test_a_held_submission_the_plan_comes_to_show_needs_no_apply(self):
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(surface)
        completed = []
        pipeline.submit("a", completed.append)
        self.run_all(bridge, pool)
        surface.shown = True
        surface.retry()
        self.assertEqual((completed, surface.applied), ([True], []))

    def test_an_incompatible_hold_releases_the_older_one_by_its_settlement(self):
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(
            surface, can_coalesce=lambda _previous, _current: False
        )
        completed = []
        pipeline.submit("a", lambda ok: completed.append(("a", ok)))
        self.run_all(bridge, pool)
        surface.settled["a"] = True
        pipeline.submit("b", lambda ok: completed.append(("b", ok)))
        self.run_all(bridge, pool)
        self.assertEqual(completed, [("a", True)])
        surface.settled.clear()
        pipeline.submit("c", lambda ok: completed.append(("c", ok)))
        self.run_all(bridge, pool)
        self.assertEqual(completed, [("a", True), ("b", False)])
        self.assertEqual(surface.causes, [("b", ProjectionFailureCause.SUPERSEDED)])

    def test_settlement_while_held_completes_without_applying(self):
        for settled, cause in ((True, []), (False, [("a", "not-applied")])):
            with self.subTest(settled=settled):
                surface = _HeldSurface()
                surface.blocked = True
                pipeline, bridge, pool = self.pipeline(surface)
                completed = []
                pipeline.submit("a", completed.append)
                self.run_all(bridge, pool)
                surface.settled["a"] = settled
                surface.retry()
                self.assertEqual((completed, surface.applied), ([settled], []))
                self.assertEqual(surface.causes, cause)

    def test_a_late_apply_that_fails_or_raises_names_the_cause(self):
        for outcome in ("false", "raise"):
            with self.subTest(outcome=outcome):
                surface = _HeldSurface()
                surface.blocked = True
                pipeline, bridge, pool = self.pipeline(surface)
                completed = []
                pipeline.submit("a", completed.append)
                self.run_all(bridge, pool)
                surface.blocked = False
                if outcome == "false":
                    surface.apply_result = False
                    surface.retry()
                    expected = ProjectionFailureCause.NOT_APPLIED
                else:
                    surface.apply_error = _prepare_failed()
                    with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
                        surface.retry()
                    expected = ProjectionFailureCause.PROJECTION_ERROR
                self.assertEqual(completed, [False])
                self.assertEqual(surface.causes, [("a", expected)])

    def test_a_newer_local_edit_confirms_and_reapplies_once_quiet(self):
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(surface)
        completed = []
        pipeline.submit("a", completed.append)
        self.run_all(bridge, pool)
        surface.blocked = False
        surface.marker = 1
        surface.quiet = False
        surface.retry()
        self.assertEqual((completed, surface.applied), ([True], []))
        surface.retry()
        self.assertEqual(surface.applied, [])
        surface.quiet = True
        surface.retry()
        self.assertEqual((completed, surface.applied), ([True], ["a"]))
        self.assertEqual(surface.retries, [])

    def test_a_newer_edit_that_never_settles_is_dropped_after_the_limit(self):
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(surface)
        completed = []
        pipeline.submit("a", completed.append)
        self.run_all(bridge, pool)
        surface.blocked = False
        surface.marker = 1
        surface.quiet = False
        for _ in range(5):
            surface.retry()
        self.assertEqual((completed, surface.applied), ([True], []))
        self.assertEqual((surface.retries, surface.causes), ([], []))

    def test_failures_before_the_apply_name_their_cause(self):
        def prepare(value):
            if value == "broken":
                raise _prepare_failed()
            return value

        surface = _HeldSurface()
        pipeline, bridge, pool = self.pipeline(
            surface,
            prepare=prepare,
            can_coalesce=lambda _previous, _current: False,
        )
        completed = []
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            pipeline.submit("broken", completed.append)
            self.run_all(bridge, pool)
        pipeline.submit("first", completed.append)
        pipeline.submit("replaced", completed.append)
        pipeline.submit("last", completed.append)
        self.run_all(bridge, pool)
        pipeline.cleanup()
        pipeline.submit("closed", completed.append)
        self.assertEqual(completed, [False, False, True, True, False])
        self.assertEqual(
            surface.causes,
            [
                ("broken", ProjectionFailureCause.PREPARATION_ERROR),
                ("replaced", ProjectionFailureCause.SUPERSEDED),
                ("closed", ProjectionFailureCause.SURFACE_CLOSED),
            ],
        )

    def test_a_worker_that_cannot_start_names_the_cause(self):
        surface = _HeldSurface()
        pipeline, _bridge, _pool = self.pipeline(
            surface, thread_pool=_FailingOnceThreadPool()
        )
        completed = []
        with self.assertLogs(_PIPELINE_LOGGER, level="ERROR"):
            pipeline.submit("a", completed.append)
        self.assertEqual(completed, [False])
        self.assertEqual(
            surface.causes, [("a", ProjectionFailureCause.PREPARATION_ERROR)]
        )
        pipeline.cleanup()

    def test_cleanup_fails_the_held_submission_once_and_stops_retrying(self):
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(surface)
        completed = []
        pipeline.submit("a", completed.append)
        self.run_all(bridge, pool)
        pipeline.cleanup()
        surface.blocked = False
        surface.retry()
        self.assertEqual((completed, surface.applied), ([False], []))
        self.assertEqual(surface.causes, [("a", ProjectionFailureCause.SURFACE_CLOSED)])

    def test_the_default_retry_runs_on_the_qt_timer(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        surface = _HeldSurface()
        surface.blocked = True
        pipeline, bridge, pool = self.pipeline(surface, retry_scheduler=None)
        self.addCleanup(pipeline.cleanup)
        completed = []
        pipeline.submit("a", completed.append)
        self.run_all(bridge, pool)
        surface.blocked = False
        deadline = time.monotonic() + 2.0
        while not completed and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        self.assertEqual(completed, [True])
