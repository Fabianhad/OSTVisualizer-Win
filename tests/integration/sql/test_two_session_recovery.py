"""Two clients, same user, same bid: a failed projection never leaves a client
stuck (2026-12-01).
The real failure: client A logged "A committed SQL mutation could not be
projected locally." (a modal from UIEventCoordinator, shown because the single
automatic recovery of that incident was already used), then showed
"SQL: SYNCING" forever with editing disabled. A second recovery request that
arrives while the automatic attempt is starting its new session got no resume,
the session start then overwrote the recovery state with CATCHING_UP, and the
worker waited for a resume that nothing would send; nothing offered Reload.
These tests use the real coordinator over fakes only (no SQL Server, no
settings): the seeded sequences come from tests/helpers/sql/two_session_model.py
and were minimized from failing seeds of the randomized hunt.
"""

import json
import logging
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from ost_visualizer.application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    ResourceRef,
    SynchronizationState,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.sql_collaboration_coordinator import (
    CONTROLLED_RECOVERY_AUTOMATIC_RETRIES,
)
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOAD_THE_DATABASE_TO_SHOW,
)
from tests.application.services.test_sql_collaboration_coordinator import (
    _SecondPassBase,
    _committed_execution,
    _durable_result,
    _state_signal,
)
from tests.helpers.sql.collaboration import (
    _Reconciliation,
    _RecoverableProjectionStore,
    _UiThreadDispatcher,
    _queue_test_mutation,
)
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    collection,
    convergence_violations,
    describe,
    residue_violations,
    run_sequence,
    terminal_violations,
)
from ost_visualizer.application.dtos.collaboration_dtos import ReconciliationResult

COORDINATOR_LOGGER = "ost_visualizer.application.services.sql_collaboration_coordinator"
# Minimal failing sequences of the seeded hunt: (client, action, choice, steps).
CONFLICT_RELOAD_REFUSED = (
    (1, "select", 69746, 0),
    (0, "delete_takeoffs", 377744, 1),
    (1, "select", 324901, 0),
)
REOPEN_WITH_A_QUEUED_PROJECTION = (
    (0, "create_takeoff", 744497, 2),
    (0, "close_reopen", 175384, 0),
)
SECOND_CONFLICT_DURING_RECOVERY = (
    (1, "select", 985878, 0),
    (0, "reorder_layers", 549698, 0),
    (1, "create_takeoff", 164604, 1),
    (0, "select", 801563, 2),
    (1, "move_selected", 119864, 1),
    (0, "fault_projection", 227121, 0),
    (0, "create_condition", 430590, 3),
    (0, "select", 884972, 0),
)


class _FailFirstLocalProjection(_Reconciliation):
    def __init__(self):
        super().__init__()
        self.local_calls = 0

    def apply(self, hydrated, projection_barrier=None, *, local_completion=False):
        self.batches.append(hydrated)
        if local_completion:
            self.local_calls += 1
            if self.local_calls == 1:
                return ReconciliationResult(applied=False)
        return ReconciliationResult(applied=True)


class SecondRecoveryRequestDuringTheAutomaticAttemptTests(_SecondPassBase):
    """The reported failure, step by step on the UI-thread dispatcher."""

    def test_the_client_recovers_without_a_dialog_and_never_stays_syncing(self):
        from ost_visualizer.presentation.coordinators import (
            ui_event_coordinator as ui_module,
        )

        dispatcher = _UiThreadDispatcher()
        store = _RecoverableProjectionStore()
        reconciliation = _FailFirstLocalProjection()
        coordinator, descriptor, _store, events, _caps = self.threaded_coordinator(
            store=store,
            dispatcher=dispatcher,
            reconciliation=reconciliation,
            register_cleanup=False,
        )
        self.addCleanup(self._shutdown_pumped, coordinator, dispatcher)
        database_id = descriptor.database_id
        dialogs = []
        ui = SimpleNamespace(
            _deferred_persistence=SimpleNamespace(cancel_for_file=lambda _id: None),
            _sql_collaboration=coordinator,
            project_data=SimpleNamespace(get_current_file_path=lambda: database_id),
            _prepare_for_modal_mutation_error=lambda _id: None,
            main_window=None,
        )

        def on_required(database_id="", reason=""):
            with patch.object(
                ui_module,
                "show_warning",
                lambda _w, _t, text, *a, **k: dialogs.append(text),
            ):
                ui_module.UIEventCoordinator._on_full_reconciliation_required(
                    ui, database_id=database_id, reason=reason
                )

        events.subscribe(AppEvents.FULL_RECONCILIATION_REQUIRED, on_required)
        states = []

        def observe(**payload):
            current = coordinator._runtime(database_id)
            states.append(
                (payload["state"], bool(current and current.recovery_requested))
            )

        events.subscribe(AppEvents.COLLABORATION_STATE_CHANGED, observe)
        healthy = _state_signal(events, database_id, SynchronizationState.HEALTHY)
        self.assertTrue(coordinator.start_database(database_id))
        self.assertTrue(dispatcher.pump_until(healthy.is_set, 3))
        runtime = coordinator._runtime(database_id)
        gate = threading.Event()
        writes = []

        def operation(label):
            def run():
                gate.wait(3)
                writes.append(label)
                return _committed_execution("0")

            return run

        results = {"one": [], "two": []}
        for label in ("one", "two"):
            _queue_test_mutation(
                coordinator,
                database_id,
                (ResourceRef("takeoffs_collection", "8", 8),),
                operation(label),
                results[label].append,
                operation_id=f"two-session-stuck-{label}",
            )
        for index, pending in enumerate(
            coordinator._pending_mutations.for_database(database_id)
        ):
            store.durable_results[pending.request.operation_id] = _durable_result(
                pending.request, f"50{index}"
            )
        gate.set()
        deadline = time.monotonic() + 3
        while len(writes) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(writes, ["one", "two"])
        session_generation = runtime.session_generation
        # UI thread: the first local projection fails and the automatic
        # recovery of the incident starts.
        self.assertTrue(dispatcher.pump_until(lambda: reconciliation.local_calls, 3))
        # Worker: it installs the recovery session before the UI runs again,
        # so the second commit's projection now belongs to an old session.
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not (
            runtime.session_generation > session_generation
            and not runtime.recovery_requested
        ):
            time.sleep(0.01)
        healthy.clear()
        with self.assertLogs(COORDINATOR_LOGGER, level="WARNING") as logged:
            self.assertTrue(
                dispatcher.pump_until(healthy.is_set, 5), describe_runtime(runtime)
            )
        self.assertTrue(
            any(
                "(local completion after a new session)" in record.getMessage()
                for record in logged.records
            ),
            [record.getMessage() for record in logged.records],
        )
        self.assertEqual(dialogs, [])
        self.assertNotIn(("catching_up", True), states)
        self.assertEqual(
            {label: values[-1].outcome_status for label, values in results.items()},
            {
                "one": MutationOutcomeStatus.COMMITTED,
                "two": MutationOutcomeStatus.COMMITTED,
            },
        )
        self.assertTrue(
            dispatcher.pump_until(
                lambda: not coordinator._pending_mutations.for_database(database_id),
                3,
            )
        )
        self.assertFalse(runtime.recovery_requested)

    def test_the_session_start_keeps_a_recovery_request_that_arrived_meanwhile(self):
        coordinator, runtime = self.ready_coordinator()
        session_generation = runtime.session_generation
        runtime.recovery_requested = True
        coordinator._capabilities.set_collaboration_state(
            runtime.database_id, SynchronizationState.RECONCILIATION_REQUIRED, "x"
        )
        from ost_visualizer.application.dtos.collaboration_dtos import (
            HydratedDatabaseChangeBatch,
        )
        from tests.helpers.sql.collaboration import _batch

        coordinator._project_session_start(
            (
                runtime.database_id,
                runtime.generation,
                session_generation,
                HydratedDatabaseChangeBatch(_batch(runtime.database_id, "", 0, 0)),
                None,
            )
        )
        self.assertEqual(
            coordinator.status(runtime.database_id).state,
            SynchronizationState.RECONCILIATION_REQUIRED,
        )
        self.assertTrue(runtime.ready_event.is_set())


def describe_runtime(runtime):
    return (
        f"session={runtime.session is not None} requested={runtime.recovery_requested} "
        f"ready={runtime.recovery_ready} attempted={runtime.recovery_attempted} "
        f"retries={getattr(runtime, 'recovery_retry_count', '-')}"
    )


class TwoSessionSequenceRegressionTests(unittest.TestCase):
    """Minimal sequences from the seeded two-client hunt."""

    def assert_clean(self, sequence):
        violations, model = run_sequence(sequence)
        self.assertEqual(violations, [], "\n".join(describe(c) for c in model.clients))

    def test_the_conflict_dialogs_reload_always_starts_a_new_recovery(self):
        # B selects a takeoff A is deleting, then selects again while the first
        # conflict's recovery runs; the second conflict's Reload was refused
        # and B stayed in "SQL: CONFLICT" with its worker waiting.
        self.assert_clean(CONFLICT_RELOAD_REFUSED)

    def test_a_second_conflict_during_a_recovery_ends_healthy(self):
        self.assert_clean(SECOND_CONFLICT_DURING_RECOVERY)

    def test_reopening_a_bid_with_a_queued_projection_opens_no_dialog(self):
        # The old runtime's committed placement finished on the new runtime as
        # a second recovery request: a background modal.
        self.assert_clean(REOPEN_WITH_A_QUEUED_PROJECTION)


class RecoveryBudgetTests(unittest.TestCase):
    """Every recovery attempt fails: bounded automatic reloads, then Reload."""

    def test_failed_automatic_reloads_end_in_reload_required_and_reload_works(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        a = model.add_client("A")
        b = model.add_client("B")
        model.open(a)
        model.open(b)
        attempts = 1 + CONTROLLED_RECOVERY_AUTOMATIC_RETRIES
        a.reconciliation.fail_next = [("local", "refuse")] + [
            ("full", "refuse")
        ] * attempts
        page = model.database.live("page")[0]
        condition = model.database.live("condition")[0]
        record = a.submit(
            "create takeoff",
            (collection("takeoff"),),
            [
                (
                    "create",
                    "takeoff",
                    {
                        "page": page,
                        "condition": condition,
                        "_requires": [("page", page), ("condition", condition)],
                    },
                )
            ],
        )
        starts_before = a.store.start_count
        for _ in range(40):
            model.round()
        runtime = a.runtime()
        status = a.coordinator.status(a.database_id)
        self.assertEqual(status.state, SynchronizationState.RECONCILIATION_REQUIRED)
        self.assertEqual(
            status.message,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOAD_THE_DATABASE_TO_SHOW,
        )
        self.assertEqual(a.store.start_count - starts_before, attempts)
        self.assertEqual(
            runtime.recovery_retry_count, CONTROLLED_RECOVERY_AUTOMATIC_RETRIES
        )
        self.assertEqual(a.background_dialogs, [])
        self.assertTrue(model.quiet(b))
        # The person clicks "SQL: RELOAD REQUIRED".
        self.assertTrue(a.coordinator.request_reload(a.database_id))
        self.assertTrue(model.settle(), describe(a))
        self.assertEqual(
            record.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual(convergence_violations(model), [])
        self.assertEqual(residue_violations(model), [])
        self.assertEqual(terminal_violations(a), [])

    def test_a_feed_read_that_always_fails_stops_at_reload_required(self):
        # A poll that raises ValueError every time (for example a marker history
        # with a delete, which collaboration_store refuses) reset the session
        # and asked for recovery each time; unfixed, the client ended on
        # "SQL: SYNCING" with no session and a modal.
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        a = model.add_client("A")
        b = model.add_client("B")
        model.open(a)
        model.open(b)
        starts = a.store.start_count
        for _ in range(200):
            a.store.arm("poll_changes", ValueError("marker history contains a delete"))
        for _ in range(30):
            model.round()
        self.assertEqual(a.state(), SynchronizationState.RECONCILIATION_REQUIRED)
        self.assertLessEqual(
            a.store.start_count - starts,
            2 * (2 + CONTROLLED_RECOVERY_AUTOMATIC_RETRIES),
        )
        self.assertEqual(a.background_dialogs, [])
        self.assertTrue(model.quiet(b))
        a.store.faults.clear()
        self.assertTrue(a.coordinator.request_reload(a.database_id))
        self.assertTrue(model.settle(), describe(a))

    def test_a_reload_while_an_attempt_runs_changes_nothing(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        a = model.add_client("A")
        model.open(a)
        runtime = a.runtime()
        runtime.recovery_requested = True
        self.assertTrue(a.coordinator.resume_controlled_recovery(a.database_id))
        self.assertFalse(a.coordinator.request_reload(a.database_id))
        self.assertTrue(runtime.recovery_ready)
        self.assertTrue(model.settle())


class ProjectionFailureLogTests(unittest.TestCase):
    def test_a_failed_projection_logs_one_warning_with_its_context(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        a = model.add_client("A")
        model.open(a)
        a.reconciliation.fail_next = [("local", "raise")]
        page = model.database.live("page")[0]
        condition = model.database.live("condition")[0]
        with self.assertLogs(COORDINATOR_LOGGER, level="WARNING") as logged:
            a.submit(
                "create takeoff",
                (collection("takeoff"),),
                [
                    (
                        "create",
                        "takeoff",
                        {
                            "page": page,
                            "condition": condition,
                            "x": 1,
                            "_requires": [("page", page), ("condition", condition)],
                        },
                    )
                ],
            )
            self.assertTrue(model.settle())
        warnings = [
            record
            for record in logged.records
            if record.getMessage().startswith("SQL changes could not be shown")
        ]
        self.assertEqual(len(warnings), 1, [r.getMessage() for r in logged.records])
        message = warnings[0].getMessage()
        self.assertIn("(local completion)", message)
        self.assertIn("entity types takeoff", message)
        self.assertIn("operations create", message)
        self.assertIn("revision 1, local revision 0", message)
        self.assertIn("an automatic reload was started", message)
        self.assertIsInstance(warnings[0].exc_info[1], RuntimeError)
        # No payload, row data or user name reaches the log.
        self.assertNotIn(page, message)
        self.assertNotIn(json.dumps(condition), message)
        self.assertEqual(a.states[-1][0], SynchronizationState.HEALTHY.value)


class RecoveryRetryDetailTests(_SecondPassBase):
    """The retry bookkeeping, one rule per test (unit level, no worker)."""

    POLICY = None

    def coordinator(self):
        from ost_visualizer.application.dtos.collaboration_dtos import (
            CollaborationPollingPolicy,
        )

        coordinator, runtime = self.ready_coordinator(
            polling_policy=CollaborationPollingPolicy(
                jitter_ratio=0.0, reconnect_backoff_seconds=(4.0, 8.0)
            )
        )
        self.now = [100.0]
        coordinator._clock = lambda: self.now[0]
        return coordinator, runtime

    def test_a_request_after_a_used_attempt_schedules_a_delayed_retry(self):
        coordinator, runtime = self.coordinator()
        runtime.recovery_attempted = True
        dispatched = []
        original_dispatcher = coordinator._dispatcher
        self.addCleanup(setattr, coordinator, "_dispatcher", original_dispatcher)
        coordinator._dispatcher = SimpleNamespace(
            dispatch=lambda callback, payload=(): dispatched.append(callback.__name__)
        )
        coordinator._on_reconciliation_required(
            (runtime.database_id, runtime.generation, "failed again")
        )
        self.assertEqual(runtime.recovery_retry_count, 1)
        self.assertEqual(runtime.recovery_retry_at, 104.0)
        self.assertFalse(runtime.recovery_ready)
        status = coordinator.status(runtime.database_id)
        self.assertEqual(status.state, SynchronizationState.CONNECTING)
        self.assertEqual(
            status.message,
            "The latest changes could not be shown. Reloading them from the "
            "database again in a moment.",
        )
        coordinator._dispatch_due_recovery_retry(runtime)
        self.assertEqual(dispatched, [])
        self.now[0] = 104.0
        coordinator._dispatch_due_recovery_retry(runtime)
        coordinator._dispatch_due_recovery_retry(runtime)
        self.assertEqual(dispatched, ["_retry_controlled_recovery"])
        self.assertIsNone(runtime.recovery_retry_at)

    def test_request_reload_resets_the_retry_budget(self):
        coordinator, runtime = self.coordinator()
        runtime.recovery_requested = True
        runtime.recovery_attempted = True
        runtime.recovery_retry_count = CONTROLLED_RECOVERY_AUTOMATIC_RETRIES
        runtime.recovery_retry_at = 50.0
        self.assertTrue(coordinator.request_reload(runtime.database_id))
        self.assertEqual(runtime.recovery_retry_count, 0)
        self.assertIsNone(runtime.recovery_retry_at)
        self.assertTrue(runtime.recovery_ready)
        self.assertFalse(coordinator.request_reload("unknown-database"))

    def test_a_due_retry_resumes_once_without_any_subscriber(self):
        coordinator, runtime = self.coordinator()
        runtime.recovery_requested = True
        runtime.recovery_attempted = True
        payload = (runtime.database_id, runtime.generation)
        coordinator._retry_controlled_recovery(payload)
        self.assertTrue(runtime.recovery_ready)
        published = self.published(coordinator, AppEvents.FULL_RECONCILIATION_REQUIRED)
        self.assertEqual(len(published), 1)
        coordinator._retry_controlled_recovery(payload)
        self.assertEqual(
            len(self.published(coordinator, AppEvents.FULL_RECONCILIATION_REQUIRED)), 1
        )
        runtime.recovery_requested = False
        runtime.recovery_ready = False
        coordinator._retry_controlled_recovery(payload)
        self.assertFalse(runtime.recovery_ready)
        coordinator._retry_controlled_recovery(("unknown-database", 1))

    def test_a_projection_failure_without_details_logs_dashes(self):
        coordinator, _runtime = self.coordinator()
        with self.assertLogs(COORDINATOR_LOGGER, level="WARNING") as logged:
            coordinator._log_projection_failure(None, "why", None, "what next")
        self.assertEqual(
            logged.records[0].getMessage(),
            "SQL changes could not be shown (recovery request): entity types -, "
            "operations -, revision -, local revision -; what next. Reason: why",
        )

    def test_a_recovery_request_for_a_closed_database_still_logs_once(self):
        coordinator, _runtime = self.coordinator()
        with self.assertLogs(COORDINATOR_LOGGER, level="WARNING") as logged:
            coordinator._request_committed_projection_recovery("closed-db", "gone")
        self.assertEqual(len(logged.records), 1)
        self.assertIn("a reload is already pending", logged.records[0].getMessage())
        self.assertEqual(
            [
                p["database_id"]
                for p in self.published(
                    coordinator, AppEvents.FULL_RECONCILIATION_REQUIRED
                )
            ],
            ["closed-db"],
        )

    def test_apply_reconciliation_logs_only_without_an_error_list(self):
        from tests.helpers.sql.collaboration import _RaisingReconciliation

        coordinator, _runtime = self.ready_coordinator(
            reconciliation=_RaisingReconciliation()
        )
        hydrated = SimpleNamespace(batch=None)
        with self.assertLogs(COORDINATOR_LOGGER, level="ERROR") as logged:
            self.assertFalse(coordinator._apply_reconciliation(hydrated).applied)
        self.assertEqual(
            logged.records[0].getMessage(), "SQL main-thread reconciliation failed"
        )
        errors = []
        with self.assertNoLogs(COORDINATOR_LOGGER, level="WARNING"):
            coordinator._apply_reconciliation(hydrated, errors=errors)
        self.assertIsInstance(errors[0], RuntimeError)

    def test_a_failing_callback_without_a_pending_entry_logs_its_error(self):
        coordinator, runtime = self.ready_coordinator()

        def broken(_result):
            raise RuntimeError("closed dialog")

        from ost_visualizer.application.dtos.collaboration_dtos import (
            QueuedMutationResult,
        )
        import uuid as _uuid

        with self.assertLogs(COORDINATOR_LOGGER, level="ERROR") as logged:
            coordinator._complete_mutation_request(
                (
                    broken,
                    QueuedMutationResult(
                        database_id=runtime.database_id,
                        runtime_generation=runtime.generation,
                        operation_id=str(_uuid.uuid4()),
                        outcome_status=MutationOutcomeStatus.COMMITTED,
                    ),
                )
            )
        self.assertEqual(
            [r.getMessage() for r in logged.records],
            ["SQL queued-mutation completion callback failed"],
        )
        self.assertFalse(runtime.recovery_requested)

    def test_a_committed_result_turned_into_a_failure_names_its_request(self):
        from ost_visualizer.application.dtos.collaboration_dtos import (
            QueuedMutationResult,
        )

        coordinator, runtime = self.ready_coordinator()
        _queue_test_mutation(
            coordinator,
            runtime.database_id,
            (ResourceRef("takeoffs_collection", "8", 8),),
            lambda: _committed_execution("1"),
            lambda _result: None,
            operation_id="named-request",
        )
        request = coordinator._pending_mutations.for_database(runtime.database_id)[
            0
        ].request
        while not runtime.mutation_requests.empty():
            runtime.mutation_requests.get_nowait()
        with self.assertLogs(COORDINATOR_LOGGER, level="WARNING") as logged:
            coordinator._complete_mutation_request(
                (
                    lambda _result: None,
                    QueuedMutationResult(
                        database_id=runtime.database_id,
                        runtime_generation=runtime.generation,
                        operation_id=request.operation_id,
                        outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                        commit_attempted=True,
                    ),
                )
            )
        message = logged.records[0].getMessage()
        self.assertIn("(committed result)", message)
        self.assertIn("entity types takeoffs_collection", message)
        self.assertIn("operations takeoff_placement", message)
        self.assertIn("an automatic reload was started", message)


class AutomaticRetrySuccessTests(unittest.TestCase):
    def test_a_successful_automatic_retry_restores_the_full_budget(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        a = model.add_client("A")
        model.open(a)
        a.reconciliation.fail_next = [("local", "refuse"), ("full", "refuse")]
        page = model.database.live("page")[0]
        condition = model.database.live("condition")[0]
        with self.assertLogs(COORDINATOR_LOGGER, level="WARNING") as logged:
            record = a.submit(
                "create takeoff",
                (collection("takeoff"),),
                [
                    (
                        "create",
                        "takeoff",
                        {
                            "page": page,
                            "condition": condition,
                            "_requires": [("page", page), ("condition", condition)],
                        },
                    )
                ],
            )
            self.assertTrue(model.settle(), describe(a))
        messages = [r.getMessage() for r in logged.records]
        self.assertTrue(any("(local completion)" in m for m in messages), messages)
        self.assertTrue(
            any(
                "(session start)" in m and "automatic reload 1 of 3" in m
                for m in messages
            ),
            messages,
        )
        self.assertEqual(a.runtime().recovery_retry_count, 0)
        self.assertIsNone(a.runtime().recovery_retry_at)
        self.assertEqual(
            record.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual(a.background_dialogs, [])


class StatusBarReloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets

        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_reload_required_is_clickable_and_asks_for_a_reload(self):
        from PySide6 import QtCore, QtGui, QtTest, QtWidgets
        from shiboken6 import delete
        from ost_visualizer.presentation.components.status_panel import StatusPanel

        panel = StatusPanel()
        self.addCleanup(delete, panel)
        requested = []
        panel.reload_requested.connect(lambda: requested.append(True))
        panel.set_collaboration_state("catching_up", "")
        QtTest.QTest.mouseClick(
            panel.collaboration_label, QtCore.Qt.MouseButton.LeftButton
        )
        self.assertEqual(requested, [])
        panel.set_collaboration_state(
            "reconciliation_required",
            SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOAD_THE_DATABASE_TO_SHOW,
        )
        self.assertEqual(
            panel.collaboration_label.cursor().shape(),
            QtCore.Qt.CursorShape.PointingHandCursor,
        )
        self.assertTrue(
            panel.collaboration_label.toolTip().endswith(
                "Click to reload the database."
            )
        )
        QtTest.QTest.mouseClick(
            panel.collaboration_label, QtCore.Qt.MouseButton.RightButton
        )
        self.assertEqual(requested, [])
        QtTest.QTest.mouseClick(
            panel.collaboration_label, QtCore.Qt.MouseButton.LeftButton
        )
        self.assertEqual(requested, [True])
        release = QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseButtonRelease,
            QtCore.QPointF(1, 1),
            QtCore.QPointF(1, 1),
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        self.assertIs(panel.eventFilter(panel.collaboration_label, release), True)
        other = QtWidgets.QLabel()
        self.addCleanup(delete, other)
        self.assertFalse(panel.eventFilter(other, release))
        self.assertEqual(requested, [True, True])
        panel.set_collaboration_state("healthy", "")
        self.assertEqual(
            panel.collaboration_label.cursor().shape(),
            QtCore.Qt.CursorShape.ArrowCursor,
        )
        self.assertFalse(panel.eventFilter(panel.collaboration_label, release))
        self.assertEqual(requested, [True, True])

    def test_the_status_reload_reloads_the_selected_sql_database(self):
        from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
            UIEventCoordinator,
        )

        calls = []
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator.ui_state_manager = SimpleNamespace(selected_file_path="db-a")
        coordinator._deferred_persistence = SimpleNamespace(
            cancel_for_file=lambda database_id: calls.append(("cancel", database_id))
        )
        coordinator._sql_collaboration = SimpleNamespace(
            request_reload=lambda database_id: calls.append(("reload", database_id))
            or True
        )
        coordinator._on_status_reload_requested()
        self.assertEqual(calls, [("cancel", "db-a"), ("reload", "db-a")])
        coordinator.ui_state_manager = SimpleNamespace(selected_file_path=None)
        coordinator._on_status_reload_requested()
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    logging.basicConfig()
    unittest.main()
