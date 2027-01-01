"""A dropped network connection is non-intrusive and keeps waiting changes
(2026-12-18), and closing never loses them silently (2026-12-20). Before, a
drop reset the session: every queued write was cancelled with a message box
each, delayed saves were dropped and the status bar showed only the state.
Now the writes queued behind the drop wait and are sent after the reconnect in
their original order; one whose item changed on another computer during the
drop, or whose lock is now held by someone else, is dropped alone with one
status message; nothing opens a message box.
Each client is a real SqlCollaborationCoordinator over one fake database
(tests/helpers/sql/two_session_model.py) whose token cache follows the
server's row versions like the real one; no SQL Server, settings or files.
"""

import logging
import os
import re
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import shiboken6
from PySide6 import QtCore, QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    CollaborationShutdownState,
    DatabaseMutationResult,
    LockHolder,
    MutationOutcomeStatus,
    SynchronizationConflict,
    SynchronizationConflictKind,
    SynchronizationState,
    lock_holder_message,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
)
from ost_visualizer.application.services import (
    sql_collaboration_coordinator as coordinator_module,
)
from ost_visualizer.application.services.active_bid_write_guard import (
    ActiveBidWriteGuard,
)
from ost_visualizer.application.services.annotation_write_service import (
    AnnotationWriteUseCases,
)
from ost_visualizer.application.services.navigation_load_service import (
    NavigationLoadService,
)
from ost_visualizer.application.services.project_operations_service import (
    ProjectOperationsService,
)
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
    ProjectWriteUseCases,
)
from ost_visualizer.application.use_cases.project.load_bid_use_case import (
    LoadBidUseCase,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.file_results import BidLoadResult
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.infrastructure.sql.errors import (
    SqlInfrastructureError,
    classify_pyodbc_error,
)
from ost_visualizer.presentation import main_window as main_window_module
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.coordinators.navigation_state_machine import (
    NavigationStateMachine,
)
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.handlers import (
    file_operation_handler as file_operation_module,
)
from ost_visualizer.presentation.handlers.plan_view_action_handler import (
    PlanViewActionHandler,
)
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.managers.ui_access_manager import Feature
from ost_visualizer.presentation.managers.ui_state_manager import UIStateManager
from ost_visualizer.presentation.managers.waiting_changes_close_guard import (
    WaitingChangesCloseGuard,
)
from ost_visualizer.presentation.texts import (
    FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SUBMITTED_BEFORE_RECONNECTING as NOT_RECONNECTED,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED as NOT_SAVED_NOTICE,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
    MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
    STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_WAS_NOT_SAVED as MORE_NOT_SAVED,
    UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF as TAKEOFF_LABEL,
    UI_EVENT_COORDINATOR_LABEL_THE_LAYER as LAYER_NAMED,
    UI_EVENT_COORDINATOR_LABEL_THE_PAGE as PAGE_NAMED,
    UI_EVENT_COORDINATOR_MESSAGE_A_PAGE_OR_LAYER_CHANGE_COULD_NOT_BE as SETTING_NOT_SAVED,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED as CHANGED_ELSEWHERE_NOTICE,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED_VERSION_NOT_CONFIRMED as UNCONFIRMED_NOTICE,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_THE_DATABASE_WAS_NOT,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING,
)
from ost_visualizer.presentation.utils import messagebox
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_SENT_AS_THE_CONNECTION,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_FILE_OR_NETWORK_ERROR_STOPPED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_WERE_NOT_SAVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_ONE_CHANGE_WAS_NOT_SAVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN,
    SQL_ERRORS_MESSAGE_SQL_SERVER_RETURNED_AN_UNEXPECTED_ERROR,
    SQL_ERRORS_MESSAGE_THE_SQL_SERVER_CONNECTION_TIMED_OUT,
    SQL_ERRORS_MESSAGE_THE_SQL_SERVER_COULD_NOT_BE,
)
from tests.application.services.write_permission_support import (
    build_project_write_service,
)
from tests.helpers.sql.two_session_model import (
    BID,
    ModelRefusal,
    TwoSessionModel,
    convergence_violations,
    entity,
)
from tests.helpers.workspace_state import make_workspace_state_model

_MODULE = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
_MAIN_WINDOW = "ost_visualizer.presentation.main_window"
_COORDINATOR_LOGGER = coordinator_module.__name__
_GUARD_LOGGER = "ost_visualizer.presentation.managers.waiting_changes_close_guard"
_ROUNDS = 150
HUNT_SEEDS = 2000
CLOSE_HUNT_SEEDS = 300
SETTINGS_HUNT_SEEDS = 150
_HUNT_STEPS = 6
REMOTE_X = 50
_LEASE_OUTLASTING_SECONDS = 60.0
_SHORT_DROP_SECONDS = 2.0
_LONG_DROP_SECONDS = 100_000.0
_PAST_THE_LIMIT_SECONDS = 601.0
_JUST_BEFORE_THE_LIMIT_SECONDS = 590.0
_HELD_SAVE_SECONDS = 10.0
_PAGE = str(BID) * 2
_PAGES = (_PAGE, "89")
_LAYERS = ("51", "52", "53")
_FAMILIES = {
    "page": "pages",
    "pages_collection": "pages",
    "layer": "layers",
    "layers_collection": "layers",
}
_ADJUSTMENTS = ("rotation", "flip_x", "flip_y", "invert", "bitonal")
_PAGE_SETTINGS = {
    "scale_factor1": 1.0,
    "scale_factor2": 12.0,
    "image_show_mode": 0,
    "rotation": 0,
    "flip_x": False,
    "flip_y": False,
    "invert": False,
    "bitonal": False,
    "area_uid": "",
    "overlay_image_path": "overlay.pdf",
    "overlay_rect": [1.0, 2.0, 30.0, 40.0],
    "overlay_rotation": 0.0,
    "overlay_resized": False,
    "deskew_rotation_overlay": 0.0,
}
_NO_OVERLAY = {
    "overlay_rect": [0.0, 0.0, 0.0, 0.0],
    "overlay_rotation": 0.0,
    "overlay_resized": False,
    "deskew_rotation_overlay": 0.0,
}
_PLACED_OVERLAY = {**_NO_OVERLAY, "overlay_rect": [0.0, 0.0, 24.0, 36.0]}
LOCK_HOLDER = LockHolder("bob", "PC-2")
_HUNTED_FIELDS = (*_PAGE_SETTINGS.keys() - {"area_uid"}, "name")
_SETTING_KINDS = (
    "area",
    "bitonal",
    "image_adjustments",
    "invert",
    "name",
    "overlay_image",
    "overlay_placement",
    "overlay_rect",
    "scale",
    "show_mode",
)
_DEPENDING_KINDS = ("overlay_image", "show_mode")
_SAME_VALUE = 1e-4
_EVEN = 0.5
_RARE = 0.2


def end_short_notices(panel):
    for _notice in range(len(panel._dropped_change_notices) + 2):
        panel._lock_refusal_notice_timer.timeout.emit()


class _Ui:
    """The real error, conflict and state handlers of UIEventCoordinator on
    one client, with a status panel and the delayed saves recorded."""

    def __init__(self, test, client):
        self.notices = []
        self.held = []
        self.released = []
        self.cancelled = []
        panel = StatusPanel()
        test.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy", "")
        for label in (panel.plan_edit_notice_label, panel.unsaved_change_label):
            label.setText = lambda text, set_text=label.setText: (
                self.notices.append(text),
                set_text(text),
            )
        self.panel = panel
        ui = UIEventCoordinator.__new__(UIEventCoordinator)
        ui._sql_collaboration = client.coordinator
        ui._status_panel = panel
        ui._icon_provider = None
        ui.main_window = None
        ui.event_bus = client.events
        ui._is_cleaning_up = False
        ui._prepare_for_modal_mutation_error = lambda _database_id: None
        ui._deferred_persistence = SimpleNamespace(
            cancel_for_file=self.cancelled.append,
            give_up_held_saves=lambda _database_id: None,
            give_up_saves=lambda _database_id: None,
            hold_file=self.held.append,
            release_file=self.released.append,
            held_count=lambda _database_id: 0,
        )
        ui.ui_state_manager = SimpleNamespace(selected_file_path=client.database_id)
        ui._plan_view_handler = None
        ui._placement = SimpleNamespace(force_exit=lambda: None)
        client.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT, ui._on_synchronization_conflict
        )
        client.events.subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED, ui._on_collaboration_state_changed
        )
        client.events.subscribe(
            AppEvents.LOCK_REFUSAL_NOTICE, ui._on_lock_refusal_notice
        )
        client.events.subscribe(
            AppEvents.SLOW_SAVE_STATE_CHANGED, ui._on_slow_save_state_changed
        )
        client.events.subscribe(AppEvents.SLOW_SAVE_FAILED, ui._on_slow_save_failed)
        client.events.subscribe(AppEvents.STATUS_NOTICE, ui._on_status_notice)
        self.ui = ui
        self.client = client
        self.plan = PlanViewActionHandler.__new__(PlanViewActionHandler)
        self.plan._event_bus = client.events

    @staticmethod
    def _failed(result):
        return result.outcome_status not in {
            MutationOutcomeStatus.COMMITTED,
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }

    def present(self, result):
        """What the plan does with an edit of its items that failed."""
        if self._failed(result):
            self.plan._notify_lost_edit(result, ())

    def present_sidebar(self, result):
        """What the sidebars and dialogs do with a write that failed."""
        if self._failed(result):
            self.ui.present_queued_mutation_error(
                self.client.database_id, "Edit Condition", result
            )


def _process_state():
    patched = (coordinator_module._DatabaseRuntime, coordinator_module.time)
    return patched, frozenset(threading.enumerate())


class _DropBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(self._assert_nothing_left_behind, *_process_state())
        self.boxes = []
        self.conflict_dialogs = []
        created = self.conflict_dialogs

        class Dialog:
            def __init__(dialog, _icons, message, actions, _parent):
                created.append((message, actions))

            @staticmethod
            def selected_action():
                return None

        for target, value in (
            ("SynchronizationConflictDialog", Dialog),
            ("exec_with_ost_blocking", lambda *_args: None),
            ("delete_later_if_valid", lambda *_args: None),
            ("isValid", lambda *_args: True),
        ):
            patcher = patch(f"{_MODULE}.{target}", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        report = patch.object(
            messagebox,
            "_report",
            side_effect=lambda *args, **_kwargs: self.boxes.append(args),
        )
        report.start()
        self.addCleanup(report.stop)
        self.model = TwoSessionModel()
        self.addCleanup(self._close, self.model)
        self.model.seed_bid(takeoffs=3)
        self.a = self.model.add_client(
            "A", user="alice", computer="PC-1", cached_versions=True
        )
        self.b = self.model.add_client(
            "B", user="bob", computer="PC-2", cached_versions=True
        )
        self.model.database.stale_conflicts_for = self.a.database_id
        for client in (self.a, self.b):
            self.model.open(client)
        self.takeoffs = self.model.database.live("takeoff")
        self.ui = _Ui(self, self.a)

    def _close(self, model):
        self.assertEqual(model.close(), [])

    def _assert_nothing_left_behind(self, patched, threads):
        """Every setUp cleans up after itself, also when a subtest calls it again."""
        now, running = _process_state()
        self.assertEqual(now, patched)
        left = running - threads
        for thread in left:
            thread.join(_LOAD_SECONDS)
        self.assertEqual([thread.name for thread in left if thread.is_alive()], [])

    def rounds(self, until=None, count=_ROUNDS, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)
            if until is not None and until():
                return True
        return until is None

    def edit(self, client, uid, x, *, lease=None):
        """A write that takes its version from the cache when it runs, as the
        real write services do."""
        operation = client.submit(
            f"edit {uid}",
            (entity("takeoff", uid),),
            [("update", ("takeoff", uid), {"x": x}, None)],
            mutation_type=(
                CollaborationMutationType.PLAN_GEOMETRY
                if lease is not None
                else CollaborationMutationType.TAKEOFF_PROPERTIES
            ),
            use_lease=lease,
            cache_checked=True,
        )
        if client is self.a:
            operation.results_hook = self.ui.present
        return operation

    def remote_change(self, uid, x=REMOTE_X):
        operation = self.edit(self.b, uid, x)
        self.assertTrue(
            self.rounds(lambda: bool(operation.results), skip=(self.a,)),
            "B's change did not commit",
        )
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def drop(self, seconds=_SHORT_DROP_SECONDS):
        """A's connection fails at its next poll and stays down for `seconds`
        of model time."""
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(seconds)

    def select(self, uid):
        row = self.model.database.rows[("takeoff", uid)]
        self.a.select(
            entity("takeoff", uid),
            (entity("condition", row["condition"]), entity("page", row["page"])),
        )
        self.assertTrue(
            self.rounds(lambda: ("takeoff", uid) in self.a.leases), "no selection"
        )
        return self.a.leases[("takeoff", uid)]

    @staticmethod
    def outcome(operation):
        final = [
            result.outcome_status
            for result in operation.results
            if result.outcome_status
            not in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }
        ]
        return final[-1] if final else None

    def x(self, uid):
        return self.model.database.rows[("takeoff", uid)]["x"]

    def healthy(self):
        return self.rounds(lambda: self.a.state() == SynchronizationState.HEALTHY)

    def queue_behind_a_drop(self, *writes, seconds=_SHORT_DROP_SECONDS):
        """The first write meets the drop: the connection fails before it
        commits and stays down for `seconds`; the others wait behind it."""
        self.a.next_fault = "fail_after_lock"
        self.a.store.go_offline(seconds)
        return [self.edit(self.a, uid, x) for uid, x in writes]


_SIGN_IN_REFUSED = "[28000] Login failed for user 'u'. (18456)"
_DATABASE_GONE = (
    '[28000] Cannot open database "X" requested by the login. '
    f"The login failed. (4060) (SQLDriverConnect); {_SIGN_IN_REFUSED}"
)


def _refused_login(text):
    return SqlInfrastructureError(classify_pyodbc_error(RuntimeError("28000", text)))


class QueuedWritesSurviveADropTests(_DropBase):
    def test_a_refused_reconnect_tells_every_waiting_write_and_can_be_repeated(self):
        """A database that is gone asks for no sign-in, but the changes that
        waited for it are told exactly as after a refused sign-in."""
        cases = (
            (_DATABASE_GONE, SynchronizationState.DISCONNECTED),
            (_SIGN_IN_REFUSED, SynchronizationState.CREDENTIAL_REQUIRED),
        )
        for text, state in cases:
            with self.subTest(state=state):
                self.doCleanups()
                self.setUp()
                before = [self.x(uid) for uid in self.takeoffs]
                writes = self.queue_behind_a_drop(
                    *[(uid, 70 + index) for index, uid in enumerate(self.takeoffs)]
                )
                self.a.store.arm("start_session", _refused_login(text))
                self.assertTrue(self.rounds(lambda: not self.a.worker_alive()))
                self.a.pump()
                self.assertEqual(self.a.state(), state)
                self.assertEqual(
                    [self.outcome(write) for write in writes],
                    [
                        MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                        MutationOutcomeStatus.CANCELLED_BEFORE_START,
                        MutationOutcomeStatus.CANCELLED_BEFORE_START,
                    ],
                )
                self.assertEqual([self.x(uid) for uid in self.takeoffs], before)
                lost = LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
                self.assertEqual(
                    self.ui.notices, [lost, MORE_NOT_SAVED.format(message=lost)]
                )
                self.assertEqual(self.boxes, [])

                self._reconnect_and_save()

    def _reconnect_and_save(self):
        stopped = []
        self.a.coordinator.stop_database_async(
            self.a.database_id, "reconnect", lambda *_args: stopped.append(True)
        )
        self.assertTrue(self.rounds(lambda: bool(stopped)))
        self.model.open(self.a)
        again = self.edit(self.a, self.takeoffs[1], 81)
        self.assertTrue(self.rounds(lambda: self.outcome(again)))
        self.assertEqual(self.outcome(again), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(self.takeoffs[1]), 81)

    def test_a_short_drop_keeps_the_queue_and_sends_it_in_order(self):
        first, second, third = self.takeoffs
        lost, kept_1, kept_2, kept_3 = self.queue_behind_a_drop(
            (first, 1), (second, 2), (third, 3), (second, 4)
        )
        self.assertTrue(
            self.rounds(
                lambda: all(op.results for op in (lost, kept_1, kept_2, kept_3))
            ),
            self.a.states[-6:],
        )
        self.assertEqual(self.outcome(lost), MutationOutcomeStatus.FAILED_BEFORE_COMMIT)
        for operation in (kept_1, kept_2, kept_3):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
            self.assertEqual(len(operation.results), 1)
        self.assertEqual((self.x(second), self.x(third)), (4, 3))
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertEqual(
            self.ui.notices.count(
                LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
            ),
            1,
            self.ui.notices,
        )
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_drop_longer_than_the_lease_with_a_remote_change_drops_only_it(self):
        first, second, third = self.takeoffs
        lost, changed, untouched = self.queue_behind_a_drop(
            (first, 1), (second, 2), (third, 3), seconds=_LEASE_OUTLASTING_SECONDS
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        self.assertEqual(changed.results, [], "a kept write was answered early")
        self.remote_change(second)
        self.assertTrue(
            self.rounds(lambda: bool(changed.results) and bool(untouched.results)),
            self.a.states[-6:],
        )
        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(untouched), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.x(third), 3)
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_a_selected_item_is_written_after_the_reconnect(self):
        first, second, _third = self.takeoffs
        lease = self.select(first)
        lost = self.queue_behind_a_drop((second, 1))[0]
        moved = self.edit(self.a, first, 9, lease=lease)
        self.assertTrue(self.rounds(lambda: bool(moved.results)), self.a.states[-6:])
        self.assertTrue(lost.results)
        self.assertEqual(self.outcome(moved), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(first), 9)
        self.assertEqual(self.boxes, [])

    def test_a_lock_now_held_by_someone_else_drops_only_that_write(self):
        first, second, third = self.takeoffs
        lost, held, free = self.queue_behind_a_drop(
            (third, 0), (first, 1), (second, 2), seconds=_LEASE_OUTLASTING_SECONDS
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        row = self.model.database.rows[("takeoff", first)]
        self.b.select(
            entity("takeoff", first),
            (entity("condition", row["condition"]), entity("page", row["page"])),
        )
        self.assertTrue(
            self.rounds(lambda: bool(held.results) and bool(free.results)),
            self.a.states[-6:],
        )
        self.assertNotEqual(self.outcome(held), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(free), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.boxes, [])
        self.b.deselect_all()

    def test_a_change_made_during_the_drop_waits_and_is_sent_after(self):
        first, second, third = self.takeoffs
        lost = self.queue_behind_a_drop((first, 1))[0]
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        self.assertNotEqual(self.a.state(), SynchronizationState.HEALTHY)
        waiting = self.edit(self.a, second, 7)
        changed = self.edit(self.a, third, 8)
        self.rounds(count=1)
        self.assertEqual(waiting.results, [], "a change made offline was refused")
        self.remote_change(third)
        self.assertTrue(
            self.rounds(lambda: bool(waiting.results) and bool(changed.results)),
            self.a.states[-6:],
        )
        self.assertEqual(self.outcome(waiting), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual((self.x(second), self.x(third)), (7, REMOTE_X))
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_a_queued_write_never_overwrites_a_change_that_arrived_after_it(self):
        _first, second, _third = self.takeoffs
        mine = self.edit(self.a, second, 5)
        self.remote_change(second)
        self.assertTrue(self.rounds(lambda: bool(mine.results)))
        self.assertEqual(self.outcome(mine), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_a_write_after_the_reconnect_never_takes_the_newest_version(self):
        """Seed 732: the reconnect forgot which bids were loaded, so the first
        write afterwards read the bid's versions from the server when it ran
        and overwrote a change this computer had not received yet."""
        _first, second, _third = self.takeoffs
        self.drop()
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        self.assertTrue(self.healthy())
        self.assertEqual(self.a.tokens.loaded_bid_uids(self.a.database_id), (BID,))

        mine = self.edit(self.a, second, 5)
        self.remote_change(second)
        self.assertTrue(self.rounds(lambda: bool(mine.results)))
        self.assertEqual(self.outcome(mine), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.model.database.overwrites, [])

    def test_a_change_polled_while_a_write_waits_drops_that_write(self):
        """The first write runs, the next poll brings the other computer's
        change to the item of the second write, and only then would the
        second run: with the version that change brought, it would overwrite
        a change its user never saw."""
        first, second, _third = self.takeoffs
        ahead = self.edit(self.a, first, 4)
        behind = self.edit(self.a, second, 5)
        self.remote_change(second)
        self.assertTrue(self.rounds(lambda: bool(behind.results)))
        self.assertEqual(self.outcome(ahead), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(behind), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_flapping_keeps_every_write_once(self):

        first, second, third = self.takeoffs
        writes = self.queue_behind_a_drop((first, 1), (second, 2), (third, 3))
        for _flap in range(3):
            self.drop()
            self.rounds(count=3)
        self.assertTrue(self.rounds(lambda: all(op.results for op in writes)))
        self.assertTrue(self.model.settle())
        for operation in writes[1:]:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
            self.assertEqual(_final_answers(operation), 1)
        self.assertEqual(self.boxes, [])
        self.assertEqual(convergence_violations(self.model), [])

    def test_waiting_longer_than_the_bound_drops_them_with_one_message(self):
        first, second, third = self.takeoffs
        before = (self.x(second), self.x(third))
        writes = self.queue_behind_a_drop(
            (first, 1), (second, 2), (third, 3), seconds=_LEASE_OUTLASTING_SECONDS
        )
        with patch.object(coordinator_module, "KEPT_WRITES_MAX_SECONDS", 10.0):
            self.assertTrue(self.rounds(lambda: all(op.results for op in writes)))
        for operation in writes[1:]:
            self.assertEqual(
                self.outcome(operation), MutationOutcomeStatus.CANCELLED_BEFORE_START
            )
        self.assertEqual((self.x(second), self.x(third)), before)

        self.assertEqual(self.boxes, [])
        lost = LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
        self.assertEqual(self.ui.notices, [lost, MORE_NOT_SAVED.format(message=lost)])


class DelayedSavesAreHeldTests(_DropBase):
    def test_waiting_writes_are_kept_up_to_and_including_the_limit(self):
        keeps = self.a.coordinator.keeps_writes_for_reconnect
        database_id = self.a.database_id
        self.assertFalse(keeps(database_id))
        self.assertFalse(keeps("unknown"))
        self.drop(_LONG_DROP_SECONDS)
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        started = self.a.runtime().drop_started_at
        for waited, kept in ((0.0, True), (600.0, True), (600.5, False)):
            with (
                self.subTest(waited),
                patch.object(
                    self.a.coordinator, "_clock", lambda waited=waited: started + waited
                ),
            ):
                self.assertEqual(keeps(database_id), kept)
        self.a.store.go_offline(0)
        self.assertTrue(self.healthy())
        self.rounds(count=2)
        self.assertFalse(keeps(database_id))

    def test_a_drop_holds_the_delayed_saves_and_the_reconnect_releases_them(self):
        self.drop()
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        self.assertIn(self.a.database_id, self.ui.held)
        self.assertEqual(self.ui.cancelled, [])
        self.assertTrue(self.healthy())
        self.assertIn(self.a.database_id, self.ui.released)
        self.assertEqual(self.ui.cancelled, [])
        self.assertEqual(self.boxes, [])


ACCESS_FILE = "other.mdb"
_LOAD_SECONDS = 5


class _PlanlessCoordinator(UIEventCoordinator):
    def __getattr__(self, name):
        value = MagicMock(name=name)
        self.__dict__[name] = value
        return value


class _DelayedSavesBase(_DropBase):
    """Real: the bid selection and page edit handlers, the bid loader, the
    delayed saves, the SQL queueing of the write service and client A's
    coordinator. The database reader, the views and the sending of the queued
    request are stand-ins."""

    sql_bids = ("1", "2")

    def setUp(self):
        super().setUp()
        client = self.a
        database = client.database_id
        self.sql_1, self.sql_2 = (BidRef(database, bid) for bid in self.sql_bids)
        self.access_bid = BidRef(ACCESS_FILE, "9")
        self.sent = []
        self.access_saves = True
        aggregate = OstAggregate(MagicMock())
        aggregate.find_bid_info = lambda _ref: None
        aggregate.get_current_file_path = lambda: database
        self.data = data = ProjectDataService(aggregate)
        owners = {}
        data.get_bid = lambda ref: owners.setdefault(ref, object())
        workspace = SimpleNamespace(
            uses_sql_workspace=lambda path: path == database,
            load_bid_state=lambda *_args: None,
            save_page_view=lambda *_args: None,
            save_active_page=lambda *_args: None,
        )
        loader = NavigationLoadService(client.capabilities._registry, client.dispatcher)
        self.addCleanup(loader.cleanup)
        operations = ProjectOperationsService(data, loader)
        files = SimpleNamespace(
            prepare_bid_load=self._read_bid, apply_bid_load=lambda _path: None
        )
        tokens = SimpleNamespace(load_bid=lambda *_args: None)
        operations.configure_use_cases(
            None,
            None,
            LoadBidUseCase(aggregate, data, files, tokens, workspace),
            None,
        )
        capability = SimpleNamespace(
            is_editable=lambda path, resource=None: (
                path == ACCESS_FILE or client.capabilities.is_editable(path, resource)
            )
        )
        writes = self._build_writes(data, capability)
        self.saves = DeferredPersistenceManager(writes, workspace)
        self.addCleanup(self.saves.deleteLater)
        self.state = UIStateManager(
            SimpleNamespace(
                display_modes_synced=False,
                display_mode_3d=0,
                display_mode_2d=0,
                grayscale_enabled=False,
            )
        )
        ui = _PlanlessCoordinator.__new__(_PlanlessCoordinator)
        ui.project_data = data
        ui.ui_state_manager = self.state
        ui.project_operations = operations
        ui.ui_access_manager = SimpleNamespace(
            refresh=lambda: None,
            is_allowed=lambda feature: (
                feature == Feature.EDIT_PAGE_SETTINGS
                and capability.is_editable(self.state.selected_file_path)
            ),
            is_database_editable=lambda: capability.is_editable(
                self.state.selected_file_path
            ),
        )
        ui._update_menu_state = lambda: None
        ui._refresh_mesh_window_access = lambda: None
        ui._project_write_service = writes
        ui._deferred_persistence = self.saves
        ui._sql_collaboration = client.coordinator
        ui._nav = NavigationStateMachine()
        ui._is_cleaning_up = False
        ui._stale_write_recoveries = frozenset()
        ui._unpicked_fallback_page_uid = None
        ui.plan_view = None
        ui._tab_widget = None
        ui._resolve_bid_lock_state = lambda _ref: None
        self.window = ui
        for event, handler in (
            (AppEvents.COLLABORATION_STATE_CHANGED, ui._on_collaboration_state_changed),
            (
                AppEvents.DATABASE_CAPABILITIES_CHANGED,
                ui._on_database_capabilities_changed,
            ),
            (AppEvents.KEPT_WRITES_EXPIRED, ui._on_kept_writes_expired),
        ):
            client.events.subscribe(event, handler)
        ui.set_status_panel(self.ui.panel)
        self.open_bid(self.sql_1)

    def _build_writes(self, data, capability):
        writes = ProjectWriteService.__new__(ProjectWriteService)
        writes.logger = logging.getLogger("tests.delayed_saves_stay")
        writes._project_data = data
        writes._bid_write_guard = ActiveBidWriteGuard(data)
        writes._connection_manager = None
        writes._stored_setting_readers = {}
        writes._database_capability_service = capability
        writes._sql_collaboration_provider = lambda: SimpleNamespace(
            uses_sql_collaboration=lambda path: path == self.a.database_id,
            queue_request=self._queue,
        )
        writes.save_page_invert = lambda *_args: self.access_saves
        return writes

    def _read_bid(self, bid_uid, _path):
        page_uid = bid_uid * 2
        return BidLoadResult(
            pages={page_uid: Page(uid=page_uid, name=page_uid, image_path="x.pdf")}
        )

    def _queue(self, request, _execute, _callback):
        self.sent.append(
            (
                request.bid_uid,
                [(item.resource_id, item.bid_uid) for item in request.resources],
            )
        )
        return 1

    def _finish_loading(self, bid_ref):
        deadline = time.monotonic() + _LOAD_SECONDS
        while (
            self.state.get_selected_bid_ref() != bid_ref and time.monotonic() < deadline
        ):
            self.a.pump()
            time.sleep(0.005)
        self.assertEqual(self.state.get_selected_bid_ref(), bid_ref)
        self.state.active_page_uid = bid_ref.bid_uid * 2

    def open_bid(self, bid_ref):
        self.window.handle_bid_selection(bid_ref)
        self._finish_loading(bid_ref)

    def drop_and_hold_an_edit(self, seconds=_SHORT_DROP_SECONDS):
        self.window.toggle_page_invert(True)
        self.drop(seconds)
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        self.assertTrue(self.saves.has_held_settings(self.a.database_id))


class DelayedSavesStayWithTheirBidTests(_DelayedSavesBase):
    """2026-12-23: a delayed page save is sent for the bid it was made in,
    whatever is open by then."""

    def test_a_held_save_is_sent_for_its_bid_whatever_is_open(self):
        moves = {
            "another bid of the database": lambda: self.open_bid(self.sql_2),
            "a bid of another database": lambda: self.open_bid(self.access_bid),
            "a project row": lambda: self.window._on_file_selected("x", "p1"),
        }
        for name, move in moves.items():
            with self.subTest(name):
                self.sent.clear()
                self.open_bid(self.sql_1)
                self.drop_and_hold_an_edit()
                move()
                self.assertEqual(self.sent, [])
                self.assertTrue(self.healthy())
                self.assertTrue(self.saves.flush())
                self.assertEqual(self.sent, [(1, [("11", 1)])])
                self.assertEqual(self.saves.pending_count, 0)

    def file_handler(self):
        client = self.a
        registry = client.capabilities._registry
        entry = FileEntry.for_descriptor(
            registry.resolve(client.database_id), is_checked=True
        )
        self.warnings, self.unloaded, self.stopped, self.asked = [], [], [], []
        self.unload_anyway = False
        for target, name, value in (
            (
                file_operation_module,
                "show_warning",
                lambda _parent, _title, message, *_a, **_k: self.warnings.append(
                    message
                ),
            ),
            (
                client.coordinator,
                "stop_database_async",
                lambda _database_id, reason, *_a: self.stopped.append(reason),
            ),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return file_operation_module.FileOperationHandler(
            None,
            None,
            client.events,
            SimpleNamespace(file_entries=[entry], update_entries=lambda _entries: None),
            file_operation_module.FileOperationHandlerServices(
                cleanup_deleted_files_use_case=None,
                file_loading_service=SimpleNamespace(is_loaded=lambda _path: True),
                working_directory_service=None,
                unload_file_fn=lambda path: self.unloaded.append(path) or True,
                deferred_persistence_manager=self.saves,
                ui_access_manager=None,
                sql_collaboration_coordinator=client.coordinator,
                close_guard=SimpleNamespace(
                    changes_waiting_for_a_reload=lambda _database_id: 0,
                    confirm_unload_without_settings=lambda _parent, _name, count: (
                        self.asked.append(count) or self.unload_anyway
                    ),
                ),
            ),
            make_workspace_state_model(),
            file_operation_module.FileOperationDatabaseServices(
                database_descriptor_registry=registry
            ),
        )

    def assert_given_up_once(self):
        self.assertFalse(self.saves.has_held_settings(self.a.database_id))
        self.assertFalse(self.data.get_page("11").invert)
        self.assertEqual(self.ui.notices.count(SETTING_NOT_SAVED), 1)

    def assert_nothing_is_sent_after_the_reconnect(self):
        self.a.store.go_offline(0)
        self.assertTrue(self.healthy())
        self.assertTrue(self.saves.flush())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.ui.notices.count(SETTING_NOT_SAVED), 1)

    def test_a_held_save_blocks_unload_and_reconnect_only_until_the_limit(self):
        self.drop_and_hold_an_edit(_LONG_DROP_SECONDS)
        handler = self.file_handler()
        handler.unload_file_path(self.a.database_id)
        self.assertEqual((self.asked, self.warnings), ([1], []))
        handler._restart_sql_connection(self.a.database_id)
        self.assertEqual(self.warnings, [NOT_RECONNECTED])
        self.warnings.clear()
        self.assertEqual((self.unloaded, self.stopped), ([], []))
        self.assertTrue(self.data.get_page("11").invert)
        self.assertNotIn(SETTING_NOT_SAVED, self.ui.notices)
        self.model.tick(_PAST_THE_LIMIT_SECONDS)
        handler._restart_sql_connection(self.a.database_id)
        self.assert_given_up_once()
        handler.unload_file_path(self.a.database_id)
        self.assertEqual(self.stopped, ["reconfigured"])
        self.assertEqual(self.unloaded, [self.a.database_id])
        self.assertEqual(self.warnings, [])
        self.assert_nothing_is_sent_after_the_reconnect()

    def test_unload_anyway_drops_a_held_save_only_when_the_unload_goes_ahead(self):
        uid = self.takeoffs[0]
        for refused in (False, True):
            with self.subTest(refused=refused):
                self.doCleanups()
                self.setUp()
                self.drop_and_hold_an_edit(_LEASE_OUTLASTING_SECONDS)
                edit = self.edit(self.a, uid, 5)
                if refused:
                    self.remote_change(uid)
                handler = self.file_handler()
                self.unload_anyway = True
                handler.unload_file_path(self.a.database_id)
                self.assertEqual((self.asked, self.unloaded), ([1], []))
                self.assertTrue(self.saves.has_held_settings(self.a.database_id))
                self.assertTrue(self.data.get_page("11").invert)
                self.assertTrue(self.healthy())
                self.assertTrue(self.saves.flush())
                self.rounds(count=6)
                self.assertIsNotNone(self.outcome(edit))
                self.assertTrue(self.saves.flush())
                self.assertEqual(self.data.get_page("11").invert, refused)
                self.assertEqual(self.unloaded, [] if refused else [self.a.database_id])
                self.assertEqual(len(self.warnings), int(refused))
                self.assertEqual(self.sent, [(1, [("11", 1)])] if refused else [])
                self.assertEqual(self.saves.pending_count, 0)

    def test_a_refused_reconnect_runs_once_the_held_save_is_sent(self):
        self.drop_and_hold_an_edit()
        self.file_handler()._restart_sql_connection(self.a.database_id)
        self.assertEqual((self.warnings, self.stopped), ([NOT_RECONNECTED], []))
        self.assertTrue(self.healthy())
        self.assertEqual(self.sent, [(1, [("11", 1)])])
        self.assertEqual(self.stopped, ["reconfigured"])
        self.assertEqual(self.warnings, [NOT_RECONNECTED])

    def test_a_held_save_is_given_up_with_the_queued_writes(self):
        for state in (SynchronizationState.HEALTHY, SynchronizationState.DISCONNECTED):
            with self.subTest(state):
                self.ui.panel.unsaved_change_label.clear_notice()
                self.ui.notices.clear()
                if state != SynchronizationState.HEALTHY:
                    self._refuse_the_next_reconnect()
                self.drop_and_hold_an_edit(_PAST_THE_LIMIT_SECONDS)
                self.model.tick(_PAST_THE_LIMIT_SECONDS)
                self.assertTrue(
                    self.rounds(
                        lambda: not self.saves.has_held_settings(self.a.database_id)
                    )
                )
                self.assertEqual(self.a.state(), state)
                self.assert_given_up_once()
                self.assert_nothing_is_sent_after_the_reconnect()

    def test_a_setting_given_up_while_closing_is_told_and_the_app_stays_open(self):
        self._refuse_the_next_reconnect()
        self.drop_and_hold_an_edit(_PAST_THE_LIMIT_SECONDS)
        closed = []
        guard = WaitingChangesCloseGuard(self.a.coordinator, self.saves)
        self.addCleanup(shiboken6.delete, guard)
        guard.ask(None, guard.waiting_count(), closed.append)
        box = guard.prompt
        self.addCleanup(shiboken6.delete, box)
        self.model.tick(_JUST_BEFORE_THE_LIMIT_SECONDS)
        guard.refresh()
        self.assertTrue(self.saves.has_held_settings(self.a.database_id))
        self.assertIn("waiting to be saved", box.text())
        self.model.tick(_PAST_THE_LIMIT_SECONDS)

        def given_up():
            guard.refresh()
            return not self.saves.has_held_settings(self.a.database_id)

        with self.assertLogs(_GUARD_LOGGER, "INFO") as logged:
            self.assertTrue(self.rounds(given_up))
            guard.refresh()
        self.assertNotIn("came back", "\n".join(logged.output))
        self.assertIs(guard.prompt, box)
        self.assertIn("could not be saved", box.text())
        self.assertEqual(closed, [])
        self.assert_given_up_once()
        self.assert_nothing_is_sent_after_the_reconnect()
        guard.refresh()
        self.assertIs(guard.prompt, box)
        self.assertEqual(closed, [])

    def _refuse_the_next_reconnect(self):
        store = self.a.store

        def refuse(*_args, **_kwargs):
            store._wait_while_offline()
            del store.start_session
            store.go_offline(_LONG_DROP_SECONDS)
            raise OSError(10060, "no answer")

        store.start_session = refuse

    def test_closing_when_nothing_will_reconnect_promises_no_save(self):
        self._refuse_the_next_reconnect()
        self.drop_and_hold_an_edit(_LEASE_OUTLASTING_SECONDS)
        closed = []
        guard = WaitingChangesCloseGuard(self.a.coordinator, self.saves)
        self.addCleanup(shiboken6.delete, guard)
        guard.ask(None, guard.waiting_count(), closed.append)
        box = guard.prompt
        self.addCleanup(shiboken6.delete, box)
        self.assertIn("waiting to be saved", box.text())
        self.a.store.arm("start_session", DatabaseCatalogError("database is gone"))
        self.model.tick(_LEASE_OUTLASTING_SECONDS)
        self.assertTrue(self.rounds(lambda: not self.a.worker_alive()))
        guard.refresh()
        self.assertIs(guard.prompt, box)
        self.assertIn("could not be saved", box.text())
        self.assertEqual(closed, [])

    def test_a_held_save_does_not_block_unload_when_nothing_reconnects(self):
        self._refuse_the_next_reconnect()
        self.drop_and_hold_an_edit(_LEASE_OUTLASTING_SECONDS)
        self.a.store.arm("start_session", DatabaseCatalogError("database is gone"))
        self.model.tick(_LEASE_OUTLASTING_SECONDS)
        self.assertTrue(
            self.rounds(lambda: not self.saves.has_held_settings(self.a.database_id))
        )
        self.assertFalse(self.a.worker_alive())
        self.assertFalse(
            self.a.coordinator.keeps_writes_for_reconnect(self.a.database_id)
        )
        self.file_handler().unload_file_path(self.a.database_id)
        self.assertEqual((self.asked, self.warnings), ([], []))
        self.assertEqual(self.unloaded, [self.a.database_id])
        self.assert_given_up_once()

    def test_a_held_save_lost_to_a_read_only_database_is_reported(self):
        self.a.store.arm(
            "start_session",
            DatabaseCatalogError("no permission", read_only_required=True),
        )
        self.window.toggle_page_invert(True)
        self.drop()
        failures = []
        self.saves.save_failed.connect(failures.append)
        self.assertTrue(
            self.rounds(lambda: self.a.state() == SynchronizationState.READ_ONLY)
        )
        self.assertEqual(failures, [None])
        self.assertFalse(self.data.get_page("11").invert)
        self.assertEqual(self.saves.held_count(self.a.database_id), 0)

    def test_a_save_ended_by_the_database_state_is_restored_and_shown(self):
        endings = {
            "read-only": (
                DatabaseCatalogError("no", read_only_required=True),
                SynchronizationState.READ_ONLY,
            ),
            "sign-in": (
                DatabaseCatalogError("no", credential_required=True),
                SynchronizationState.CREDENTIAL_REQUIRED,
            ),
            "expired": (
                DatabaseCatalogError("no", session_expired=True),
                SynchronizationState.DISCONNECTED,
            ),
            "other error": (
                DatabaseCatalogError("no"),
                SynchronizationState.DISCONNECTED,
            ),
            "unexpected error": (
                RuntimeError("no"),
                SynchronizationState.DISCONNECTED,
            ),
            "stopped": (None, SynchronizationState.STOPPED),
        }
        first = True
        for name, (refusal, state) in endings.items():
            for dropped in (False, True):
                if not first:
                    self.setUp()
                first = False
                with self.subTest(name, dropped=dropped):
                    self.end_a_waiting_save(refusal, state, dropped=dropped)

    def end_a_waiting_save(self, refusal, state, *, dropped):
        self.window.toggle_page_invert(True)
        self.saves._timer.stop()
        logger = "ost_visualizer.presentation.managers.deferred_persistence_manager"
        with self.assertLogs(logger, "WARNING") as logs:
            if refusal is not None:
                self.a.store.arm(
                    "start_session" if dropped else "poll_changes", refusal
                )
            if dropped:
                self.drop()
                self.assertTrue(
                    self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
                )
            if refusal is None:
                runtime = self.a.runtime()
                self.a.coordinator.stop_database_async(self.a.database_id, "test")
                runtime.command_event.release_all()
                self.assertTrue(
                    self.a.dispatcher.pump_until(
                        lambda: self.a.state() == state, _LOAD_SECONDS
                    )
                )
            else:
                self.assertTrue(self.rounds(lambda: not self.a.worker_alive()))
                self.rounds(count=2)
                self.assertEqual(self.a.state(), state)
        self.assertEqual(len(logs.records), 1)
        self.assertFalse(self.data.get_page("11").invert)
        self.assertEqual(self.saves.pending_count, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.ui.notices.count(SETTING_NOT_SAVED), 1)
        self.assertEqual(self.ui.panel.unsaved_change_label.text(), SETTING_NOT_SAVED)

    def test_a_released_save_outlives_another_catch_up(self):
        states = []
        self.a.events.subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED,
            lambda state="", **_kwargs: states.append(state),
        )
        self.drop_and_hold_an_edit(_LEASE_OUTLASTING_SECONDS)
        self.assertTrue(self.healthy())
        self.saves._timer.stop()
        self.rounds(count=6)
        self.assertEqual(states[-3:], ["healthy", "catching_up", "healthy"])
        self.assertTrue(self.data.get_page("11").invert)
        self.assertTrue(self.saves.flush())
        self.assertEqual(self.sent, [(1, [("11", 1)])])
        self.assertNotIn(SETTING_NOT_SAVED, self.ui.notices)

    def test_a_save_waits_through_a_catch_up_that_makes_the_database_read_only(self):
        self.window.toggle_page_invert(True)
        self.a.capabilities.set_collaboration_state(
            self.a.database_id, SynchronizationState.CATCHING_UP, ""
        )
        self.window._on_database_capabilities_changed(self.a.database_id)
        self.assertTrue(self.saves.flush())
        self.assertEqual(self.sent, [])
        self.assertTrue(self.data.get_page("11").invert)
        self.a.coordinator._set_state(self.a.database_id, SynchronizationState.HEALTHY)
        self.assertTrue(self.saves.flush())
        self.assertEqual(self.sent, [(1, [("11", 1)])])

    def test_an_edit_made_while_another_bid_loads_is_sent_for_the_old_bid(self):
        self.window.handle_bid_selection(self.sql_2)
        self.assertEqual(self.state.get_selected_bid_ref(), self.sql_1)
        self.window.toggle_page_invert(True)
        self._finish_loading(self.sql_2)
        self.assertTrue(self.saves.flush())
        self.assertEqual(self.sent, [(1, [("11", 1)])])

    def test_a_failing_access_save_does_not_lose_the_waiting_sql_save(self):
        self.drop_and_hold_an_edit()
        self.open_bid(self.access_bid)
        self.access_saves = False
        self.window.toggle_page_invert(True)
        self.assertTrue(self.healthy())
        self.window.handle_bid_selection(self.sql_1)
        self.assertEqual(self.state.get_selected_bid_ref(), self.access_bid)
        self.assertTrue(self.saves._timer.isActive())
        self.assertFalse(self.saves.flush())
        self.assertEqual(self.sent, [(1, [("11", 1)])])
        self.access_saves = True


class _SharedRows:
    """The settings of client A's pages and layers in the shared model: the
    write transaction of the real writer (edit locks of other sessions and
    versions checked first, the first locked item named, everything undone when
    the write is refused), the page and layer use cases and the
    read of the stored settings. `before` holds steps run just before the next
    write transactions, where another session can slip in."""

    def __init__(self, client):
        self.client = client
        self.database = client.database
        self.before = []
        self.sent = []
        self.fault = ""

    def execute(self, request, operation):
        if self.before:
            self.before.pop(0)()
        with self.database.guard:
            conflict = self._held(request) or self._changed(request)
            if conflict is not None:
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.CONFLICT,
                    conflict=conflict,
                )
            self.staged = {}
            self.recorded = {}
            value = operation(self)
            self._commit(request)
            self.sent.append({key: dict(row) for key, row in self.staged.items()})
            marker = self.database.markers[request.operation_id]
            fault, self.fault = self.fault, ""
            if fault == "lost_reply":
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    commit_attempted=True,
                )
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED,
                value=value,
                resulting_versions={
                    change.resource: change.resulting_version
                    for change in marker["changes"]
                    if change.resulting_version is not None
                },
                commit_attempted=True,
                consumed_lock_tokens=self._consumed(request),
            )

    def _held(self, request):
        locks = self.database.server._live_locks()
        checked = {item.resource for item in request.expected_versions}
        for resource in sorted(checked.union(request.resources)):
            lock = locks.get(resource.lease_identity)
            if lock is not None and lock["owner"] != request.session_id:
                return SynchronizationConflict(
                    request.database_id,
                    resource,
                    lock_holder_message(LOCK_HOLDER),
                    kind=SynchronizationConflictKind.LEASE,
                    lock_holder=LOCK_HOLDER,
                )
        return None

    def _changed(self, request):
        versions, _deleted = self.client.tokens.read_server_state(
            request.database_id,
            tuple(item.resource for item in request.expected_versions),
        )
        stored = dict(versions)
        for item in request.expected_versions:
            actual = stored.get(item.resource)
            if actual != item.expected:
                return SynchronizationConflict(
                    request.database_id,
                    item.resource,
                    "changed",
                    expected=item.expected,
                    actual=actual,
                )
        return None

    @staticmethod
    def _consumed(request):
        return tuple(
            token
            for token in request.required_lock_tokens
            if token not in request.retained_lock_tokens
        )

    def _commit(self, request):
        steps = [
            ("update", key, self.staged.get(key, {}), None)
            if key in self.database.rows
            else ("touch", key)
            for key in self.recorded
        ]
        self.database.commit(
            request.session_id,
            SimpleNamespace(
                operation_id=request.operation_id,
                request_hash=request.request_hash,
                mutation_type=CollaborationMutationType(request.mutation_type),
                resources=request.resources,
            ),
            steps,
            consumed=self._consumed(request),
            required=request.required_lock_tokens,
            stored_value=True,
        )

    def record(self, resource, _operation, *, changed_fields=(), payload=""):
        del changed_fields, payload
        self.recorded[resource.lease_identity] = resource

    def _row(self, key):
        return {**self.database.rows[key], **self.staged.get(key, {})}

    def _write(self, kind, uid, **values):
        self.staged.setdefault((kind, str(uid)), {}).update(values)
        return True

    def reader(self, kind):
        def read(_database_id, uids):
            return {
                uid: self._row((kind, uid))
                for uid in uids
                if (kind, uid) in self.database.rows
            }

        return read

    def _save_scale(self, _database_id, uid, factor1, factor2):
        row = self._row(("page", uid))
        ratio = (factor2 / factor1) / (row["scale_factor2"] / row["scale_factor1"])
        return self._write(
            "page",
            uid,
            scale_factor1=factor1,
            scale_factor2=factor2,
            overlay_rect=[value * ratio for value in row["overlay_rect"]],
        )

    def _save_overlay_image(self, _database_id, uid, path):
        row = self._row(("page", uid))
        if path == row["overlay_image_path"]:
            return True
        values = dict(_PLACED_OVERLAY if path else _NO_OVERLAY, overlay_image_path=path)
        if not path or not row["image_path"]:
            values["image_show_mode"] = 1 if path else 0
        return self._write("page", uid, **values)

    def _save_all_layers(self, _database_id, _bid_uid, show, uids):
        if any(("layer", uid) not in self.database.rows for uid in uids):
            return False
        for uid in uids:
            self._write("layer", uid, show=show)
        return True

    def use_cases(self):
        def page(*names):
            return lambda _database_id, uid, *values: self._write(
                "page", uid, **dict(zip(names, values, strict=True))
            )

        saves = {
            "save_page_scale": self._save_scale,
            "save_page_name": page("name"),
            "save_page_show_mode": page("image_show_mode"),
            "save_page_invert": page("invert"),
            "save_page_bitonal": page("bitonal"),
            "save_page_area": page("area_uid"),
            "save_page_overlay_image": self._save_overlay_image,
            "save_page_overlay_rect": page("overlay_rect"),
            "save_page_overlay_placement": page(
                "overlay_rect",
                "overlay_rotation",
                "overlay_resized",
                "deskew_rotation_overlay",
            ),
            "save_page_image_adjustments": lambda _database_id, uids, *values: [
                page(*_ADJUSTMENTS)(_database_id, uid, *values) for uid in uids
            ],
            "update_layer_show": lambda _database_id, uid, show, *, bid_uid: (
                self._write("layer", uid, show=show)
            ),
            "update_all_layers_show": self._save_all_layers,
        }
        return {name: SimpleNamespace(execute=save) for name, save in saves.items()}


class _SharedSettingsBase(_DelayedSavesBase):
    """2026-12-24: client A's page and layer settings while client B changes
    the same bid. Beyond _DelayedSavesBase the real write service sends the
    write, and a change of the pages or layers reaches the real handler of the
    main window as RemoteChangeReconciliationService publishes it: the pages
    are replaced and a reconnect reports both families. The T-SQL is a
    stand-in; no SQL Server is used."""

    sql_bids = (str(BID), "2")

    def setUp(self):
        self.before_shown = []
        super().setUp()
        self.ui.ui.project_data = self.data
        self.window._sidebar.bid_layers_sidebar = None

    def _build_writes(self, data, capability):
        client = self.a
        database = self.model.database
        for uid in _PAGES:
            database.seed(
                "page",
                dict(_PAGE_SETTINGS, name=f"A-{uid}", image_path="x.pdf"),
                uid=uid,
            )
        for uid in _LAYERS:
            database.seed("layer", {"name": f"L-{uid}", "show": True}, uid=uid)
        for each in (self.a, self.b):
            each.reconciliation.local.update(
                {
                    (kind, uid): dict(database.rows[kind, uid])
                    for kind, uids in (("page", _PAGES), ("layer", _LAYERS))
                    for uid in uids
                }
            )
            each.tokens.load_bid(each.database_id, str(BID))
        self.rows = rows = _SharedRows(client)
        use_cases = dict.fromkeys(ProjectWriteUseCases.__dataclass_fields__)
        use_cases.update(rows.use_cases())
        writes = build_project_write_service(
            **use_cases,
            **dict.fromkeys(AnnotationWriteUseCases.__dataclass_fields__, object()),
            event_bus=client.events,
            bid_write_guard=ActiveBidWriteGuard(data),
            project_data_service=data,
            mutation_executor=rows,
            session_registry=client.sessions,
            concurrency_tokens=client.tokens,
            database_capability_service=client.capabilities,
            sql_collaboration_provider=lambda: client.coordinator,
            condition_family_reader=None,
        )
        writes._stored_setting_readers = {
            kind: rows.reader(kind) for kind in ("page", "layer")
        }
        self._follow_reconciliation(client.reconciliation)
        return writes

    def _follow_reconciliation(self, reconciliation):
        apply = reconciliation.apply

        def applied(hydrated, projection_barrier=None, *, local_completion=False):
            if self.before_shown:
                self.before_shown.pop(0)()
            result = apply(
                hydrated, projection_barrier, local_completion=local_completion
            )
            if result.applied:
                self._project(hydrated, local_completion)
            return result

        reconciliation.apply = applied

    def _project(self, hydrated, local_completion):
        changed = {"pages": set(), "layers": set()}
        reported = set()
        for change in hydrated.batch.changes:
            family = _FAMILIES.get(change.resource.resource_type)
            if family is None:
                continue
            reported.add(family)
            if change.resource.resource_type in {"page", "layer"}:
                changed[family].add(change.resource.resource_id)
        if not reported:
            return
        self.data.replace_remote_bid_families(
            self.sql_1, self._read_bid(self.sql_1.bid_uid, None), reported
        )
        self.window._on_remote_bid_content_changed(
            self.a.database_id,
            self.sql_1.bid_uid,
            sorted(reported),
            {family: sorted(changed[family]) for family in reported},
            {},
            local_completion=local_completion,
        )

    def _read_bid(self, bid_uid, path):
        if bid_uid != str(BID):
            return super()._read_bid(bid_uid, path)
        local = self.a.reconciliation.local
        pages = {
            uid: Page(
                uid=uid,
                image_path=local["page", uid]["image_path"],
                **{
                    name: tuple(value) if isinstance(value, list) else value
                    for name, value in local["page", uid].items()
                    if name in _PAGE_SETTINGS or name == "name"
                    if name != "area_uid"
                },
            )
            for uid in _PAGES
            if ("page", uid) in local
        }
        return BidLoadResult(
            pages=pages,
            page_area_selections={
                uid: local["page", uid]["area_uid"] or None for uid in pages
            },
            bid_layers=[
                BidLayer(uid, str(BID), row["name"], row["show"], int(uid))
                for uid in _LAYERS
                if (row := local.get(("layer", uid))) is not None
            ],
        )

    def other(self, kind, uid, **values):
        """Client B saves `values` of one page or layer, or deletes it."""
        step = ("update", (kind, uid), values, None)
        operation = self.b.submit(
            "other session",
            (entity(kind, uid),),
            [step if values else ("delete", (kind, uid), None)],
            cache_checked=True,
        )
        self.assertTrue(self.rounds(lambda: bool(operation.results), skip=(self.a,)))
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def slip_in(self, kind, uid, **values):
        """A commit in the middle of client A's save, by a program that does
        not ask for the edit locks."""
        database = self.model.database
        self.rows.before.append(
            lambda: database.commit(
                self.b.runtime().session.session_id,
                SimpleNamespace(
                    operation_id=str(uuid.uuid4()),
                    request_hash="",
                    mutation_type=CollaborationMutationType.PROJECT_WRITE,
                    resources=(),
                ),
                [("update", (kind, uid), values, None)],
            )
        )

    def hold(self, kind, *uids):
        """Client B takes the edit lock of these items, as an open dialog does."""
        placed = self.model.database.server.place(
            self.b.runtime().session.session_id, [entity(kind, uid) for uid in uids]
        )
        self.assertEqual(len(placed), len(uids))

    def lock_owners(self, *uids):
        locks = self.model.database.server._live_locks()
        return {
            uid: lock["owner"]
            for uid in uids
            if (lock := locks.get(entity("layer", uid).lease_identity)) is not None
        }

    def lose_the_connection(self, seconds=_SHORT_DROP_SECONDS):
        self.drop(seconds)
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )

    def settle(self):
        """The connection is back, everything waiting is sent and answered."""
        self.assertTrue(self.healthy())
        self.assertTrue(self.saves.flush())
        self.rounds(count=8)
        self.assertEqual(self.saves.pending_count, 0)

    def queue(self, kind, *updates):
        """A setting sent at once, not after the half second."""
        results = []
        self.window._project_write_service.queue_page_settings(
            self.a.database_id, self.sql_1.bid_uid, kind, list(updates), results.append
        )
        return results

    def assert_outcomes(self, results, outcome):
        self.assertEqual(
            [
                result.outcome_status
                for result in results
                if result.outcome_status
                not in {
                    MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                }
            ],
            [outcome],
        )

    @staticmethod
    def dropped_notice(label, name):
        return CHANGED_ELSEWHERE_NOTICE.format(item=label.format(name=name))

    def stored(self, kind, uid, *names):
        row = self.model.database.rows[kind, uid]
        return tuple(row[name] for name in names)

    def shown(self, uid, *names):
        page = self.data.get_page(uid)
        return tuple(getattr(page, name) for name in names)

    def shown_layers(self):
        return {
            layer.uid: layer.show
            for layer in self.data.get_bid_layer_snapshot()
            if layer.uid in _LAYERS
        }

    def notices(self):
        return [text for text in self.ui.notices if text]


class SettingsSharedWithAnotherSessionTests(_SharedSettingsBase):
    def test_a_change_of_the_page_from_another_session_keeps_the_waiting_save(self):
        self.window.toggle_page_invert(True)
        self.saves._timer.stop()
        self.other("page", _PAGE, name="B-1")
        self.rounds(count=4)
        self.assertEqual(self.shown(_PAGE, "name"), ("B-1",))
        self.assertEqual(self.saves.pending_count, 1)
        self.settle()
        self.assertEqual(self.stored("page", _PAGE, "invert", "name"), (True, "B-1"))
        self.assertEqual(self.shown(_PAGE, "invert", "name"), (True, "B-1"))
        self.assertEqual(self.notices(), [])

    def test_a_reconnect_keeps_the_waiting_page_and_layer_saves(self):
        self.window.toggle_page_invert(True)
        self.window.update_layer_visibility_deferred(_LAYERS[0], False)
        self.lose_the_connection()
        self.settle()
        self.assertEqual(self.stored("page", _PAGE, "invert"), (True,))
        self.assertEqual(self.stored("layer", _LAYERS[0], "show"), (False,))
        self.assertEqual(self.shown(_PAGE, "invert"), (True,))
        self.assertFalse(self.shown_layers()[_LAYERS[0]])

    def test_a_reload_of_the_database_keeps_the_waiting_save(self):
        self.window.toggle_page_invert(True)
        self.saves._timer.stop()
        self.window._on_database_refreshed(self.a.database_id, external_change=True)
        self.assertEqual(self.saves.pending_count, 1)
        self.settle()
        self.assertEqual(self.stored("page", _PAGE, "invert"), (True,))

    def test_a_scale_is_sent_when_someone_renamed_the_page(self):
        for waiting in ("queued", "drop"):
            with self.subTest(waiting):
                if waiting == "drop":
                    self.setUp()
                    self.lose_the_connection()
                    self.other("page", _PAGE, name="B-1")
                    results = self.queue("scale", [_PAGE, 1.0, 48.0])
                else:
                    self.other("page", _PAGE, name="B-1")
                    results = self.queue("scale", [_PAGE, 1.0, 48.0])
                self.settle()
                self.assert_outcomes(results, MutationOutcomeStatus.COMMITTED)
                self.assertEqual(
                    self.stored("page", _PAGE, "name", "scale_factor2"), ("B-1", 48.0)
                )
                self.assertEqual(
                    self.shown(_PAGE, "name", "scale_factor2"), ("B-1", 48.0)
                )
                self.assertEqual(self.notices(), [])

    def test_a_setting_someone_else_changed_is_dropped_with_its_whole_group(self):
        moved = [[5.0, 5.0, 30.0, 40.0], 0.0, False, 0.0]
        cases = {
            "the same scale": ("scale", [1.0, 48.0], {"scale_factor2": 24.0}),
            "one half of the scale": ("scale", [1.0, 48.0], {"scale_factor1": 0.5}),
            "the overlay turned": (
                "overlay_placement",
                moved,
                {"overlay_rotation": 90.0},
            ),
            "the overlay resized": (
                "overlay_rect",
                moved[:1],
                {"overlay_rect": [1.0, 2.0, 60.0, 80.0]},
            ),
            "another overlay image": (
                "overlay_placement",
                moved,
                {"overlay_image_path": "other.pdf"},
            ),
            "one of the image adjustments": (
                "image_adjustments",
                [90, False, False, False, False],
                {"bitonal": True},
            ),
            "the display mode": ("show_mode", [2], {"image_show_mode": 1}),
            "the overlay removed under a display mode": (
                "show_mode",
                [1],
                {**_NO_OVERLAY, "overlay_image_path": ""},
            ),
            "the overlay replaced under a display mode": (
                "show_mode",
                [1],
                {**_PLACED_OVERLAY, "overlay_image_path": "other.pdf"},
            ),
            "the display mode under a removed overlay": (
                "overlay_image",
                [""],
                {"image_show_mode": 2},
            ),
            "the display mode under a replaced overlay": (
                "overlay_image",
                ["new.pdf"],
                {"image_show_mode": 2},
            ),
            "the overlay moved under a new overlay": (
                "overlay_image",
                ["new.pdf"],
                {"overlay_rect": [5.0, 5.0, 30.0, 40.0]},
            ),
            "the inverted colors": ("invert", [True], {"invert": True}),
            "the black and white image": ("bitonal", [True], {"bitonal": True}),
            "the name": ("name", ["A-new"], {"name": "B-1"}),
            "the area": ("area", ["7"], {"area_uid": "8"}),
        }
        for index, (name, (kind, values, theirs)) in enumerate(cases.items()):
            with self.subTest(name):
                if index:
                    self.setUp()
                self.lose_the_connection()
                results = self.queue(kind, [_PAGE, *values])
                self.other("page", _PAGE, **theirs)
                before = self.model.database.rows["page", _PAGE]
                self.settle()
                self.assert_outcomes(results, MutationOutcomeStatus.CONFLICT)
                self.assertEqual(self.model.database.rows["page", _PAGE], before)
                self.assertEqual(self.rows.sent, [])
                self.assertEqual(
                    self.notices(), [self.dropped_notice(PAGE_NAMED, before["name"])]
                )

    def test_a_setting_beside_the_one_someone_else_changed_is_sent(self):
        cases = {
            "display mode beside the scale": (
                "show_mode",
                [2],
                {"scale_factor2": 24.0},
            ),
            "invert beside bitonal": ("invert", [True], {"bitonal": True}),
            "scale beside the overlay": (
                "scale",
                [1.0, 48.0],
                {"overlay_rotation": 90.0},
            ),
            "area beside the display mode": ("area", ["7"], {"image_show_mode": 1}),
            "overlay removed beside the scale": (
                "overlay_image",
                [""],
                {"name": "B-1", "invert": True},
            ),
            "display mode beside the overlay place": (
                "show_mode",
                [1],
                {"overlay_rect": [5.0, 5.0, 30.0, 40.0]},
            ),
        }
        for index, (name, (kind, values, theirs)) in enumerate(cases.items()):
            with self.subTest(name):
                if index:
                    self.setUp()
                self.lose_the_connection()
                results = self.queue(kind, [_PAGE, *values])
                self.other("page", _PAGE, **theirs)
                self.settle()
                self.assert_outcomes(results, MutationOutcomeStatus.COMMITTED)
                self.assertEqual(
                    self.stored("page", _PAGE, *theirs), tuple(theirs.values())
                )
                self.assertEqual(len(self.rows.sent), 1)
                self.assertEqual(self.notices(), [])

    def test_a_change_slipping_in_after_the_comparison_is_compared_once_more(self):
        renamed, rescaled = {"name": "B-1"}, {"scale_factor2": 24.0}
        cases = {
            "another setting": ([renamed], MutationOutcomeStatus.COMMITTED),
            "the same setting": ([rescaled], MutationOutcomeStatus.CONFLICT),
            "a second one": ([renamed, renamed], MutationOutcomeStatus.CONFLICT),
        }
        for index, (name, (slips, outcome)) in enumerate(cases.items()):
            with self.subTest(name):
                if index:
                    self.setUp()
                self.lose_the_connection()
                results = self.queue("scale", [_PAGE, 1.0, 48.0])
                self.other("page", _PAGE, image_show_mode=1)
                for values in slips:
                    self.slip_in("page", _PAGE, **values)
                self.settle()
                self.assert_outcomes(results, outcome)
                self.assertEqual(self.rows.before, [])
                sent = outcome == MutationOutcomeStatus.COMMITTED
                self.assertEqual(len(self.rows.sent), int(sent))
                self.assertEqual(len(self.notices()), int(not sent))

    def test_all_layers_leaves_out_only_the_layer_someone_else_changed(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.lose_the_connection()
        self.other("layer", _LAYERS[1], show=False)
        theirs = self.model.database.rows["layer", _LAYERS[1]]
        self.settle()
        self.assertEqual(
            self.rows.sent,
            [{("layer", uid): {"show": False} for uid in (_LAYERS[0], _LAYERS[2])}],
        )
        self.assertIs(self.model.database.rows["layer", _LAYERS[1]], theirs)
        self.assertEqual(self.shown_layers(), dict.fromkeys(_LAYERS, False))
        self.assertEqual(
            self.notices(), [self.dropped_notice(LAYER_NAMED, f"L-{_LAYERS[1]}")]
        )

    def test_a_layer_left_out_of_all_layers_shows_its_stored_state(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.window.update_all_layers_visibility_deferred(True)
        self.lose_the_connection()
        self.other("layer", _LAYERS[1], show=False)
        self.settle()
        expected = {_LAYERS[0]: True, _LAYERS[1]: False, _LAYERS[2]: True}
        self.assertEqual(
            {uid: self.stored("layer", uid, "show")[0] for uid in _LAYERS}, expected
        )
        self.assertEqual(self.shown_layers(), expected)
        self.assertEqual(len(self.notices()), 1)

    def test_all_layers_sends_the_rest_when_layers_were_added_and_deleted(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.lose_the_connection()
        created = self.b.submit(
            "a new layer",
            (entity("layers_collection", str(BID)),),
            [("create", "layer", {"name": "New", "show": True})],
        )
        self.assertTrue(self.rounds(lambda: bool(created.results), skip=(self.a,)))
        self.other("layer", _LAYERS[0])
        self.settle()
        for uid in _LAYERS[1:]:
            self.assertEqual(self.stored("layer", uid, "show"), (False,))
        self.assertNotIn(("layer", _LAYERS[0]), self.model.database.rows)
        self.assertEqual(self.shown_layers(), dict.fromkeys(_LAYERS[1:], False))
        self.assertEqual(len(self.notices()), 1)

    def test_all_layers_with_every_layer_changed_sends_nothing(self):
        self.window.update_layer_visibility_deferred(_LAYERS[0], False)
        self.assertTrue(self.saves.flush())
        self.rounds(count=4)
        self.window.update_all_layers_visibility_deferred(True)
        self.lose_the_connection()
        self.other("layer", _LAYERS[0], show=True)
        sent = len(self.rows.sent)
        self.settle()
        self.assertEqual(len(self.rows.sent), sent)
        self.assertEqual(self.shown_layers(), dict.fromkeys(_LAYERS, True))
        self.assertEqual(len(self.notices()), 1)

    def test_all_layers_repeats_the_comparison_once_for_each_layer(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.lose_the_connection()
        self.other("layer", _LAYERS[0], name="renamed")
        for name in ("one", "two", "three"):
            self.slip_in("layer", _LAYERS[1], name=name)
        self.settle()
        self.assertEqual(self.stored("layer", _LAYERS[0], "show"), (False,))
        self.assertEqual(self.stored("layer", _LAYERS[1], "show"), (True,))
        self.assertEqual(self.stored("layer", _LAYERS[2], "show"), (False,))
        self.assertTrue(self.shown_layers()[_LAYERS[1]])
        self.assertEqual(len(self.notices()), 1)

    def test_all_layers_and_a_single_layer_see_each_other(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.assertTrue(self.saves.flush())
        self.rounds(count=4)
        versions = {
            change.resource.resource_id
            for change in self.model.database.changes
            if change.resource.resource_type == "layer" and change.resulting_version
        }
        self.assertLessEqual(set(_LAYERS), versions)

    def test_a_deleted_page_is_a_conflict_and_nothing_is_sent(self):
        self.window.toggle_page_invert(True)
        self.lose_the_connection()
        results = self.queue("name", ["89", "still sent"])
        self.other("page", _PAGE)
        self.settle()
        self.assert_outcomes(results, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(len(self.rows.sent), 1)
        self.assertEqual(len(self.notices()), 1)

    def test_only_the_conflicting_item_among_several_is_dropped(self):
        self.window.toggle_page_invert(True)
        self.window.update_layer_visibility_deferred(_LAYERS[0], False)
        self.lose_the_connection()
        self.other("page", _PAGE, invert=True)
        self.settle()
        self.assertEqual(self.rows.sent, [{("layer", _LAYERS[0]): {"show": False}}])
        self.assertEqual(
            self.notices(), [self.dropped_notice(PAGE_NAMED, f"A-{_PAGE}")]
        )

    def test_a_second_edit_while_waiting_keeps_the_first_base(self):
        for theirs, outcome in (({}, True), ({"invert": True}, False)):
            with self.subTest(theirs):
                if theirs:
                    self.setUp()
                self.window.toggle_page_invert(True)
                self.window.toggle_page_invert(False)
                self.lose_the_connection()
                if theirs:
                    self.other("page", _PAGE, **theirs)
                self.settle()
                self.assertEqual(len(self.rows.sent), int(outcome))
                stored = bool(theirs)
                self.assertEqual(self.stored("page", _PAGE, "invert"), (stored,))
                self.assertEqual(self.shown(_PAGE, "invert"), (stored,))
                self.assertEqual(len(self.notices()), int(not outcome))

    def test_own_writes_of_the_page_are_never_a_conflict(self):
        for fault in ("", "lost_reply"):
            with self.subTest(fault or "answered"):
                if fault:
                    self.setUp()
                first = self.queue("scale", [_PAGE, 1.0, 48.0])
                second = self.queue("scale", [_PAGE, 1.0, 96.0])
                moved = self.queue("overlay_rect", [_PAGE, [9.0, 9.0, 30.0, 40.0]])
                self.window.toggle_page_invert(True)
                self.window.toggle_page_bitonal(True)
                self.rows.fault = fault
                self.rounds(count=3)
                self.settle()
                self.settle()
                for results in (first, second, moved):
                    self.assert_outcomes(results, MutationOutcomeStatus.COMMITTED)
                self.assertEqual(
                    self.stored("page", _PAGE, "scale_factor2", "invert", "bitonal"),
                    (96.0, True, True),
                )
                self.assertEqual(self.notices(), [])

    def test_a_change_not_yet_shown_is_not_taken_as_the_base(self):
        results = []

        def second_edit():
            self.assertEqual(self.stored("page", _PAGE, "invert"), (True,))
            self.assertEqual(self.shown(_PAGE, "scale_factor2"), (12.0,))
            results.append(self.queue("scale", [_PAGE, 1.0, 48.0]))

        self.other("page", _PAGE, scale_factor2=24.0)
        self.before_shown.append(second_edit)
        self.window.toggle_page_invert(True)
        self.assertTrue(self.saves.flush())
        self.rounds(count=3)
        self.settle()
        [results] = results
        self.assert_outcomes(results, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.stored("page", _PAGE, "scale_factor2"), (24.0,))
        self.assertEqual(self.shown(_PAGE, "scale_factor2"), (24.0,))

    def test_a_dropped_save_shows_the_stored_value_of_the_other_session(self):
        for lost in (False, True):
            with self.subTest(lost=lost):
                if lost:
                    self.setUp()
                self.window._on_overlay_display_mode_requested(2)
                self.saves._timer.stop()
                if lost:
                    self.lose_the_connection()
                self.other("page", _PAGE, image_show_mode=1)
                if not lost:
                    self.rounds(count=3)
                self.settle()
                self.assertEqual(self.stored("page", _PAGE, "image_show_mode"), (1,))
                self.assertEqual(self.shown(_PAGE, "image_show_mode"), (1,))
                self.assertEqual(len(self.notices()), 1)

    def test_a_save_for_a_bid_no_longer_open_is_compared_the_same_way(self):
        for theirs, sent in (({"name": "B-1"}, 1), ({"invert": True}, 0)):
            with self.subTest(theirs):
                if not sent:
                    self.setUp()
                self.window.toggle_page_invert(True)
                self.lose_the_connection()
                self.open_bid(self.access_bid)
                self.other("page", _PAGE, **theirs)
                self.settle()
                self.assertEqual(len(self.rows.sent), sent)
                self.assertEqual(self.stored("page", _PAGE, "invert"), (True,))
                self.assertEqual(len(self.notices()), 1 - sent)


class LayersHeldByAnotherSessionTests(_SharedSettingsBase):
    """2026-12-24: Show or Hide All Layers while another session holds the edit
    lock of some layers: only those are left out, restored and named."""

    def hide_all_while_held(self, *held, drop=False, changed=()):
        self.window.update_all_layers_visibility_deferred(False)
        if drop or changed:
            self.lose_the_connection()
        for uid in changed:
            self.other("layer", uid, name=f"B-{uid}", show=False)
        self.hold("layer", *held)
        self.settle()

    def assert_hidden(self, *hidden):
        expected = {uid: uid not in hidden for uid in _LAYERS}
        self.assertEqual(
            {uid: self.stored("layer", uid, "show")[0] for uid in _LAYERS}, expected
        )
        self.assertEqual(self.shown_layers(), expected)
        self.assertEqual(
            self.rows.sent,
            [{("layer", uid): {"show": False} for uid in hidden}] if hidden else [],
        )

    def test_only_the_held_layers_are_left_out_and_named_in_one_notice(self):
        first, second, third = _LAYERS
        one, several = (
            'The layer "{}" was not changed because another user is editing it.',
            "These layers were not changed because another user is editing them: {}.",
        )
        cases = (
            ((second,), (first, third), one.format("L-52")),
            ((first, third), (second,), several.format("L-51, L-53")),
            (_LAYERS, (), several.format("L-51, L-52, L-53")),
        )
        started = False
        for held, hidden, notice in cases:
            for drop in (False, True):
                with self.subTest(held=held, drop=drop):
                    if started:
                        self.setUp()
                    started = True
                    self.hide_all_while_held(*held, drop=drop)
                    self.assert_hidden(*hidden)
                    self.assertEqual(self.notices(), [notice])
                    self.assertEqual(
                        self.lock_owners(*_LAYERS),
                        dict.fromkeys(held, self.b.runtime().session.session_id),
                    )
                    self.assertEqual(self.boxes, [])

    def test_a_held_and_a_changed_layer_are_both_left_out(self):
        first, changed, third = _LAYERS
        for held, sent in (((first,), (third,)), ((first, third), ())):
            with self.subTest(held=held):
                if not sent:
                    self.setUp()
                self.hide_all_while_held(*held, changed=(changed,))
                self.assertEqual(
                    self.rows.sent, [{("layer", uid): {"show": False}} for uid in sent]
                )
                self.assertEqual(
                    self.shown_layers(),
                    {uid: uid not in (changed, *sent) for uid in _LAYERS},
                )
                notices = [notice for notice in self.notices() if notice]
                self.assertEqual(len(notices), 2)
                self.assertIn(self.dropped_notice(LAYER_NAMED, "B-52"), notices)

    def test_two_waiting_changes_show_the_stored_state_of_a_held_layer(self):
        for later in (False, True):
            with self.subTest(later=later):
                if later:
                    self.setUp()
                self.hold("layer", _LAYERS[1])
                for show in (False, later):
                    self.window.update_all_layers_visibility_deferred(show)
                    self.assertTrue(self.saves.flush())
                self.rounds(count=8)
                self.assertEqual(len(self.rows.sent), 2)
                expected = {uid: later or uid == _LAYERS[1] for uid in _LAYERS}
                self.assertEqual(
                    {uid: self.stored("layer", uid, "show")[0] for uid in _LAYERS},
                    expected,
                )
                self.assertEqual(self.shown_layers(), expected)

    def test_a_layer_locked_after_the_comparison_is_left_out(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.lose_the_connection()
        self.other("layer", _LAYERS[0], name="renamed")
        self.rows.before.extend((lambda: None, lambda: self.hold("layer", _LAYERS[1])))
        self.settle()
        self.assertEqual(self.rows.before, [])
        self.assert_hidden(_LAYERS[0], _LAYERS[2])
        self.assertEqual(len(self.notices()), 1)

    def test_the_held_layer_is_reported_once_after_a_lost_reply(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.hold("layer", _LAYERS[1])
        self.rows.fault = "lost_reply"
        self.assertTrue(self.saves.flush())
        self.rounds(count=6)
        self.settle()
        self.assert_hidden(_LAYERS[0], _LAYERS[2])
        self.assertEqual(len(self.notices()), 1)

    def test_a_held_layer_of_a_bid_no_longer_open_is_reported_without_its_name(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.lose_the_connection()
        self.open_bid(self.access_bid)
        self.hold("layer", _LAYERS[1])
        self.settle()
        self.assertEqual(
            {uid: self.stored("layer", uid, "show")[0] for uid in _LAYERS},
            {uid: uid == _LAYERS[1] for uid in _LAYERS},
        )
        self.assertEqual(
            self.notices(),
            ["Some layers were not changed because another user is editing them."],
        )

    def test_a_single_held_layer_is_refused_as_before(self):
        self.window.update_layer_visibility_deferred(_LAYERS[1], False)
        self.hold("layer", _LAYERS[1])
        self.settle()
        self.assert_hidden()
        self.assertEqual(self.notices(), [lock_holder_message(LOCK_HOLDER)])

    def test_a_lock_on_the_whole_layer_list_refuses_the_change_as_before(self):
        self.window.update_all_layers_visibility_deferred(False)
        self.rows.before.append(
            lambda: (
                self.model.database.server.locks.clear(),
                self.hold("layers_collection", str(BID)),
            )
        )
        self.settle()
        self.assert_hidden()
        self.assertEqual(self.notices(), [lock_holder_message(LOCK_HOLDER)])


class OverlayAndDisplayModeTests(_SharedSettingsBase):
    """2026-12-24: a page never ends up showing only an overlay it lost."""

    names = ("overlay_image_path", "image_show_mode")

    def test_own_overlay_and_display_mode_changes_are_not_a_conflict(self):
        for fault in ("", "lost_reply"):
            with self.subTest(fault or "answered"):
                if fault:
                    self.setUp()
                self.rows.fault = fault
                results = [
                    self.queue("show_mode", [_PAGE, 2]),
                    self.queue("overlay_image", [_PAGE, "new.pdf"]),
                    self.queue("show_mode", [_PAGE, 1]),
                    self.queue("overlay_image", [_PAGE, ""]),
                ]
                self.rounds(count=3)
                self.settle()
                self.settle()
                for result in results:
                    self.assert_outcomes(result, MutationOutcomeStatus.COMMITTED)
                self.assertEqual(self.stored("page", _PAGE, *self.names), ("", 0))
                self.assertEqual(self.shown(_PAGE, *self.names), ("", 0))
                self.assertEqual(self.notices(), [])

    def test_a_waiting_overlay_only_is_not_stored_without_its_overlay(self):
        self.window._on_overlay_display_mode_requested(1)
        self.lose_the_connection()
        self.other(
            "page", _PAGE, overlay_image_path="", image_show_mode=0, **_NO_OVERLAY
        )
        self.settle()
        self.assertEqual(self.stored("page", _PAGE, *self.names), ("", 0))
        self.assertEqual(self.shown(_PAGE, *self.names), ("", 0))
        self.assertEqual(len(self.notices()), 1)


def _same(first, second):
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)):
        return len(first) == len(second) and all(map(_same, first, second))
    if isinstance(first, float) or isinstance(second, float):
        return abs(first - second) < _SAME_VALUE
    return (first or "") == (second or "")


class _SettingsHunt:
    """Random settings of client A and random changes, edit locks and
    deletions of client B, with drops and lost replies. A value client B stored
    may only be replaced by an edit that was made with that value on screen."""

    def __init__(self, test, seed):
        self.test = test
        self.rng = NonCryptographicRandom(seed)
        self.database = test.model.database
        self.broken = []
        self.edits = []
        self.shown_at = {}
        self.theirs = set()
        self.own_values = {}
        self.layers_shown = None
        self.replaced_overlays = []
        self.number = 100
        rows = test.rows
        commit = rows._commit

        def checked(request):
            self.check(request, rows.staged)
            commit(request)

        rows._commit = checked
        coordinator = test.a.coordinator
        queue_request = coordinator.queue_request

        def queued(request, *work):
            layers = request.resources[0].resource_type == "layers_collection"
            self.shown_at[request.operation_id] = (
                self.layers_shown if layers else self.shown()
            )
            return queue_request(request, *work)

        coordinator.queue_request = queued

    def fresh(self):
        self.number += 1
        return self.number

    def page(self):
        return self.rng.choice((_PAGE, _PAGE, _PAGE, *_PAGES))

    def shown(self):
        areas = self.test.data.get_page_area_selections()
        values = {
            ("page", page.uid): {
                **{name: getattr(page, name) for name in _HUNTED_FIELDS},
                "area_uid": areas.get(page.uid),
            }
            for page in self.test.data.get_all_pages()
        }
        layers = self.test.shown_layers()
        return values | {("layer", uid): {"show": layers[uid]} for uid in layers}

    def check(self, request, staged):
        rescaled = any("scale_factor2" in row for row in staged.values())
        for key, row in staged.items():
            for name, value in row.items():
                stored = self.database.rows[key][name]
                known = [
                    self.shown_at[request.operation_id].get(key, {}).get(name),
                    *self.own_values.get((key, name), ()),
                ]
                if (
                    (key, name) in self.theirs
                    and not _same(value, stored)
                    and not (rescaled and name == "overlay_rect")
                    and not any(_same(stored, each) for each in known)
                ):
                    self.broken.append(
                        f"{key} {name}: {value} replaced {stored}, shown {known[0]}"
                    )
                self.own_values.setdefault((key, name), []).append(value)
                self.theirs.discard((key, name))
            stored = {**self.database.rows[key], **row}
            if (
                key[0] == "page"
                and stored["image_show_mode"]
                and not stored["overlay_image_path"]
            ):
                self.broken.append(f"{key} shows only an overlay it lost")

    def setting(self):
        """Client A changes one setting, as the shown page allows."""
        rng, number = self.rng, self.fresh()
        page = self.test.data.get_page(self.page())
        if page is None:
            return
        overlaid = bool(page.overlay_image_path)
        choices = {
            "scale": [1.0, float(number)],
            "name": [f"A-{number}"],
            "area": [str(number)],
            "invert": [not page.invert],
            "bitonal": [not page.bitonal],
            "image_adjustments": [90, bool(number % 2), False, page.invert, False],
            "overlay_image": [rng.choice(("", f"a-{number}.pdf"))],
        }
        if overlaid:
            place = [float(number), 1.0, 30.0, 40.0]
            choices["overlay_rect"] = [place]
            choices["overlay_placement"] = [place, 90.0, True, 0.0]
            if all(map(_final_results, self.replaced_overlays)):
                choices["show_mode"] = [rng.choice((0, 1, 2))]
        depending = [kind for kind in _DEPENDING_KINDS if kind in choices]
        kind = rng.choice([*sorted(choices), *depending, *depending])
        results = self.test.queue(kind, [page.uid, *choices[kind]])
        self.edits.append((kind, results))
        if kind == "overlay_image":
            self.replaced_overlays.append(results)

    def layers(self):
        if not self.test.saves.pending_count:
            self.layers_shown = self.shown()
        if self.test.shown_layers():
            self.test.window.update_all_layers_visibility_deferred(
                self.rng.random() < _EVEN
            )
            self.test.saves.flush()

    def commit(self, key, **values):
        steps = [("update", key, values, None) if values else ("delete", key, None)]
        self.theirs.update((key, name) for name in values)
        self.database.commit(
            self.test.b.runtime().session.session_id,
            SimpleNamespace(
                operation_id=str(uuid.uuid4()),
                request_hash="",
                mutation_type=CollaborationMutationType.PROJECT_WRITE,
                resources=(),
            ),
            steps,
        )

    def other(self):
        """Client B stores one change, always a consistent one."""
        rng, number = self.rng, self.fresh()
        kind = rng.choice(("page", "page", "layer"))
        key = (kind, self.page() if kind == "page" else rng.choice(_LAYERS))
        row = self.database.rows.get(key)
        if row is None:
            return
        if kind == "layer":
            if rng.random() < _RARE:
                self.commit(key)
            else:
                self.commit(
                    key,
                    **rng.choice(({"show": not row["show"]}, {"name": f"B-{number}"})),
                )
            return
        overlaid = bool(row["overlay_image_path"])
        self.commit(
            key,
            **rng.choice(
                (
                    {"scale_factor2": float(number)},
                    {"name": f"B-{number}"},
                    {"area_uid": str(number)},
                    {"invert": not row["invert"]},
                    {"rotation": 180},
                    {"image_show_mode": rng.choice((0, 1, 2)) if overlaid else 0},
                    {"image_show_mode": rng.choice((1, 2)) if overlaid else 0},
                    {**_NO_OVERLAY, "overlay_image_path": "", "image_show_mode": 0},
                    {**_PLACED_OVERLAY, "overlay_image_path": f"b-{number}.pdf"},
                    {"overlay_rect": [float(number), 2.0, 3.0, 4.0]}
                    if overlaid
                    else {"bitonal": not row["bitonal"]},
                )
            ),
        )

    def lock(self):
        server = self.database.server
        session = self.test.b.runtime().session.session_id
        layers = [entity("layer", uid) for uid in _LAYERS]
        for layer in layers:
            held = server.locks.get(layer.lease_identity)
            if held is not None and held["owner"] == session:
                del server.locks[layer.lease_identity]
        server.place(
            session, [layer for layer in layers if self.rng.random() < _RARE * 2]
        )

    def run(self):
        test, rng = self.test, self.rng
        for _drop in range(2):
            if rng.random() < _RARE:
                test.rows.fault = "lost_reply"
            for _step in range(rng.randrange(3)):
                rng.choice((self.setting, self.layers, self.other))()
            if rng.random() > _RARE:
                test.rounds(count=4)
            test.lose_the_connection()
            test.rounds(lambda: test.a.state() != SynchronizationState.DISCONNECTED)
            for _step in range(rng.randrange(2, 7)):
                rng.choice(
                    (
                        self.setting,
                        self.setting,
                        self.layers,
                        self.other,
                        self.lock,
                        lambda: test.rows.before.append(self.other),
                    )
                )()
            if not test.healthy():
                self.broken.append("no reconnect")
            test.saves.flush()
            test.rounds(count=10)
        test.rows.before.clear()
        test.healthy()
        test.rounds(count=10)
        self.finish()
        return self.broken

    def finish(self):
        for kind, results in self.edits:
            if len(_final_results(results)) != 1:
                self.broken.append(f"{kind} answered {len(results)} times")
        shown = self.shown()
        for key, row in shown.items():
            for name, value in row.items():
                stored = self.database.rows[key][name]
                if not _same(value, stored):
                    self.broken.append(f"{key} {name}: shown {value}, stored {stored}")
        if self.test.boxes or self.test.conflict_dialogs:
            self.broken.append("a dialog opened")


def _final_results(results):
    return [
        result
        for result in results
        if result.outcome_status
        not in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }
    ]


class SettingsHuntTests(_SharedSettingsBase):
    def test_seeded_settings_hunt(self):
        """Each seed runs on a fresh pair of computers, so a failing seed
        reproduces on its own."""
        outcomes = {}
        locked = 0
        for seed in range(SETTINGS_HUNT_SEEDS):
            if seed:
                self.doCleanups()
                self.setUp()
            hunt = _SettingsHunt(self, seed)
            self.assertEqual(hunt.run(), [], f"failing seed {seed}")
            for kind, results in hunt.edits:
                [result] = _final_results(results)
                outcomes.setdefault(kind, set()).add(result.outcome_status)
            locked += any("another user is editing" in text for text in self.notices())
        self.assertEqual(tuple(sorted(outcomes)), _SETTING_KINDS)
        for kind, seen in outcomes.items():
            self.assertIn(MutationOutcomeStatus.COMMITTED, seen, kind)
        for kind in ("overlay_placement", *_DEPENDING_KINDS):
            self.assertIn(MutationOutcomeStatus.CONFLICT, outcomes[kind], kind)
        self.assertGreater(locked, 0)


def _not_saved(count, *kinds):
    template = (
        SQL_COLLABORATION_COORDINATOR_MESSAGE_ONE_CHANGE_WAS_NOT_SAVED
        if count == 1
        else SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_WERE_NOT_SAVED
    )
    return template.format(count=count, kinds=", ".join(kinds))


class _EventOrder:
    """Records, in order, when A's kept writes expired, when a cancellation
    reached the UI thread and when the journal was recovered (each reconnect
    recovers it)."""

    def __init__(self, test):
        self.events = []
        coordinator = test.a.coordinator
        expire = coordinator._expire_kept_writes
        recover = coordinator._recover_journaled_operations
        complete = coordinator._complete_mutation_request

        def recorded_expire(runtime):
            expired = expire(runtime)
            if expired:
                self.events.append("expired")
            return expired

        def recorded_recover(runtime):
            recover(runtime)
            self.events.append("recovered")

        def recorded_complete(payload):
            if (
                payload[1].outcome_status
                == MutationOutcomeStatus.CANCELLED_BEFORE_START
            ):
                self.events.append("delivered")
            complete(payload)

        for name, value in (
            ("_expire_kept_writes", recorded_expire),
            ("_recover_journaled_operations", recorded_recover),
            ("_complete_mutation_request", recorded_complete),
        ):
            patcher = patch.object(coordinator, name, value)
            patcher.start()
            test.addCleanup(patcher.stop)

    def since_expiry(self):
        """The events after the expiry, each kind once, in order."""
        expired = self.events.index("expired")
        return list(dict.fromkeys(self.events[expired + 1 :]))

    def recovered_before_expiry(self):
        return "recovered" in self.events[: self.events.index("expired")]


class UnsavedWritesFailTheDrainTests(_DropBase):
    """A drain reports every write that was cancelled or dropped, whatever the
    order of events (2026-12-20). Before, when KEPT_WRITES_MAX_SECONDS (600 s)
    for the writes kept behind a drop ran out in the worker turn that also
    reconnected, that turn's journal recovery finished their pending entries
    before the cancellations reached the UI thread; the cancellations then no
    longer counted and the drain reported success. Unloading and reconnecting
    a file both use the single-file drain tested here."""

    def setUp(self):
        super().setUp()
        self.order = _EventOrder(self)

    def kept_writes(self, seconds=_LEASE_OUTLASTING_SECONDS):
        lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=seconds,
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        return kept

    def file_drain(self):
        drained = []
        self.a.coordinator.drain_database_mutations_async(
            self.a.database_id,
            lambda success, message: drained.append((success, message)),
        )
        return drained

    def expire(self, until, limit=10.0):
        with patch.object(coordinator_module, "KEPT_WRITES_MAX_SECONDS", limit):
            self.assertTrue(self.rounds(until))

    def assert_reported(self, drained, kept):
        for operation in kept:
            self.assertEqual(
                self.outcome(operation), MutationOutcomeStatus.CANCELLED_BEFORE_START
            )
        [(success, message)] = drained
        self.assertFalse(success, "the drain reported success after a dropped write")
        self.assertEqual(
            message.split("; "),
            [
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
                _not_saved(2, SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES),
            ],
        )

    def test_expiry_and_reconnect_in_the_same_turn_fail_the_file_drain(self):
        kept = self.kept_writes()
        drained = self.file_drain()
        self.rounds(count=30)
        self.assertEqual(drained, [])
        self.expire(lambda: bool(drained))
        self.assertEqual(self.order.since_expiry(), ["recovered", "delivered"])
        self.assert_reported(drained, kept)

    def test_expiry_just_before_the_reconnect_fails_the_file_drain(self):
        """The connection flaps: the poll right after the reconnect fails, and
        the next reconnect attempt finds the writes past the limit while the
        network is down again."""
        kept = self.kept_writes(seconds=8.0)
        drained = self.file_drain()
        store = self.a.store
        poll = store.poll_changes

        def dropping_poll(*args, **kwargs):
            store.poll_changes = poll
            store.go_offline(_SHORT_DROP_SECONDS)
            raise OSError(10054, "model network drop")

        store.poll_changes = dropping_poll
        self.addCleanup(lambda: setattr(store, "poll_changes", poll))
        self.expire(lambda: bool(drained), limit=0.5)
        self.assertTrue(self.healthy())
        self.assertEqual(self.order.since_expiry(), ["delivered", "recovered"])
        self.assert_reported(drained, kept)

    def test_expiry_just_after_the_reconnect_fails_the_file_drain(self):
        kept = self.kept_writes(seconds=8.0)
        drained = self.file_drain()
        self.assertTrue(self.rounds(lambda: "recovered" in self.order.events))
        self.assertEqual(drained, [])
        self.expire(lambda: bool(drained), limit=0.5)
        self.assertTrue(self.order.recovered_before_expiry())
        self.assertEqual(self.order.since_expiry(), ["delivered"])
        self.assert_reported(drained, kept)

    def test_a_drain_after_the_writes_were_dropped_still_reports_them_once(self):
        kept = self.kept_writes()
        self.rounds(count=30)
        self.expire(lambda: all(op.results for op in kept))
        self.assertEqual(self.order.since_expiry(), ["recovered", "delivered"])
        drained = self.file_drain()
        self.assert_reported(drained, kept)
        self.assertEqual(self.file_drain(), [(True, "")])

    def test_the_question_stays_and_tells_that_the_writes_ran_out_of_time(self):
        closing = _ClosingWindow(self, self.a)
        kept = self.kept_writes()
        closing.close()
        self.assertIsNotNone(closing.prompt())
        self.rounds(count=30)
        self.expire(lambda: not self.a.coordinator.databases_waiting_for_reconnect())
        self.assertEqual(self.order.since_expiry(), ["recovered", "delivered"])
        with self.assertLogs(_GUARD_LOGGER, "INFO") as logged:
            closing.guard.refresh()
        self.assertNotIn("came back", "\n".join(logged.output))
        self.assertIn("could not be saved", closing.prompt().text())
        self.assertEqual((closing.calls, closing.scheduled), ([], []))
        with self.assertLogs(main_window_module.logger, "WARNING") as logged:
            closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
            closing.run_scheduled()
            self.assertTrue(self.rounds(lambda: bool(closing.stops), count=40))
        self.assertEqual(closing.calls, ["hide"])
        self.assertEqual(closing.errors, [])
        self.assertIn(
            _not_saved(2, SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES),
            "\n".join(logged.output),
        )
        for operation in kept:
            self.assertEqual(
                self.outcome(operation), MutationOutcomeStatus.CANCELLED_BEFORE_START
            )


def _final_answers(operation):
    return sum(
        result.outcome_status
        not in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }
        for result in operation.results
    )


def _rounds_with_a_short_limit(test, rng, until=None):
    """Rounds with KEPT_WRITES_MAX_SECONDS short enough that the kept writes
    may run out before, at or after the reconnect."""
    with patch.object(
        coordinator_module, "KEPT_WRITES_MAX_SECONDS", rng.uniform(0.5, 20.0)
    ):
        return test.rounds(until, count=rng.randrange(1, 8) if until is None else 150)


class _FileDrain:
    """Unloading or reconnecting the file at a random moment: a single-file
    drain that waits for the writes not answered yet."""

    def __init__(self, test, submitted):
        self.waited_for = [
            operation for operation in submitted if not operation.results
        ]
        self.results = []
        test.a.coordinator.drain_database_mutations_async(
            test.a.database_id,
            lambda success, message: self.results.append((success, message)),
        )
        test.rounds(lambda: bool(self.results))

    def broken(self, test):
        if not self.results:
            return ["a file drain never finished"]
        not_saved = [
            operation
            for operation in self.waited_for
            if test.outcome(operation) != MutationOutcomeStatus.COMMITTED
        ]
        if self.results[0][0] and not_saved:
            return [f"a file drain succeeded with {len(not_saved)} writes not saved"]
        return []


def _hunt_one(test, seed):
    """Random drops (short, longer than the lease, during a save), the limit
    for kept writes running out, edits on both computers and file drains on
    A. Returns the broken invariants."""
    rng = NonCryptographicRandom(seed)
    submitted = []
    drains = []
    for _step in range(_HUNT_STEPS):
        uid = rng.choice(test.takeoffs)
        action = rng.choice(
            (
                "drop",
                "long",
                "save",
                "unknown",
                "edit",
                "remote",
                "wait",
                "expire",
                "drain",
            )
        )
        if action == "expire":
            _rounds_with_a_short_limit(test, rng)
        elif action == "drain":
            drains.append(_FileDrain(test, submitted))
        elif action == "drop":
            test.drop()
        elif action == "long":
            test.drop(seconds=rng.uniform(5.0, _LEASE_OUTLASTING_SECONDS))
        elif action == "save":
            test.a.next_fault = "fail_after_lock"
            test.a.store.go_offline(rng.uniform(1.0, _LEASE_OUTLASTING_SECONDS))
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "unknown":
            test.a.next_fault = rng.choice(("lost_reply", "lost_commit"))
            test.a.store.go_offline(rng.uniform(1.0, _LEASE_OUTLASTING_SECONDS))
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "edit":
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "remote":
            remote = test.edit(test.b, uid, rng.randrange(1000, 2000))
            test.rounds(lambda op=remote: bool(op.results), skip=(test.a,))
        else:
            test.rounds(count=rng.randrange(1, 4))
    broken = []
    if not test.rounds(lambda: all(op.results for op in submitted)):
        broken.append("a write never finished")
    if not test.model.settle():
        broken.append("did not settle")
    broken += [
        f"{operation.name} answered twice"
        for operation in submitted
        if _final_answers(operation) > 1
    ]
    broken += [f"overwrote: {item}" for item in test.model.database.overwrites]
    for drain in drains:
        broken += drain.broken(test)
    if test.boxes or test.conflict_dialogs:
        broken.append("a dialog opened")
    end_short_notices(test.ui.panel)
    if not test.ui.panel.plan_edit_notice_label.isHidden():
        broken.append("the status message stayed")
    broken.extend(convergence_violations(test.model))
    return broken


class CommitUnknownAtADropTests(_DropBase):
    """Phase D (2026-12-21): a save whose commit answer is lost with the
    connection is resolved through the operation marker after the reconnect.
    A save that committed is confirmed with no message; one that did not is
    reported once in the status bar, never in a message box. The saves queued
    behind it wait for the reconnect and are sent under the normal checks, so
    each change is applied once or reported once."""

    def unknown_behind_a_drop(self, fault, *writes, seconds=_SHORT_DROP_SECONDS):
        self.a.next_fault = fault
        self.a.store.go_offline(seconds)
        return [self.edit(self.a, uid, x) for uid, x in writes]

    def lost_notices(self):
        return self.ui.notices.count(
            LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
        )

    def finish(self, *operations):
        self.assertTrue(
            self.rounds(lambda: all(self.outcome(op) is not None for op in operations)),
            self.a.states[-6:],
        )

    def test_a_committed_save_is_confirmed_and_the_saves_behind_it_are_sent(self):
        first, second, _third = self.takeoffs
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_reply", (first, 1), (first, 5), (second, 2)
        )
        self.finish(unknown, same, other)
        for operation in (unknown, same, other):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
            self.assertEqual(_final_answers(operation), 1)
        self.assertEqual((self.x(first), self.x(second)), (5, 2))
        self.assertEqual(self.lost_notices(), 0, self.ui.notices)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_save_that_did_not_commit_is_reported_once_and_the_rest_are_sent(self):
        first, second, _third = self.takeoffs
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_commit", (first, 1), (first, 5), (second, 2)
        )
        self.finish(unknown, same, other)
        self.assertEqual(
            self.outcome(unknown), MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )
        self.assertEqual(_final_answers(unknown), 1)
        for operation in (same, other):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(first), self.x(second)), (5, 2))
        self.assertEqual(self.lost_notices(), 1, self.ui.notices)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_remote_change_after_an_own_unknown_commit_is_not_overwritten(self):
        first, second, _third = self.takeoffs
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_reply",
            (first, 1),
            (first, 5),
            (second, 2),
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.assertTrue(self.rounds(lambda: bool(unknown.results)))
        self.assertEqual(same.results, [], "a kept write was answered early")
        self.remote_change(first)
        self.finish(unknown, same, other)
        self.assertEqual(self.outcome(unknown), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(same), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(other), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(first), self.x(second)), (REMOTE_X, 2))
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_an_own_save_whose_versions_cannot_be_read_reports_the_change_behind_it(
        self,
    ):
        """Gap audit (2026-12-21): when the versions our own recovered save
        wrote cannot be read back, the change waiting behind it on the same
        item is not sent; the user is told once in the status bar, with no
        dialog and without blaming another session, and the other waiting
        changes are sent."""
        first, second, _third = self.takeoffs
        refused = self.versions_of_the_next_save_are_unreadable()
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_reply", (first, 1), (first, 5), (second, 2)
        )
        self.finish(unknown, same, other)
        self.assertEqual(set(refused), {unknown.operation_id})
        self.assertEqual(
            [self.outcome(op) for op in (unknown, same, other)],
            [
                MutationOutcomeStatus.COMMITTED,
                MutationOutcomeStatus.CONFLICT,
                MutationOutcomeStatus.COMMITTED,
            ],
        )
        self.assertEqual((self.x(first), self.x(second)), (1, 2))
        self.assertEqual(
            self.ui.notices, [UNCONFIRMED_NOTICE.format(item=TAKEOFF_LABEL)]
        )
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def versions_of_the_next_save_are_unreadable(self):
        """However often the app asks for them; returns the refused questions."""
        markers = self.model.database.markers
        earlier, refused = set(markers), []
        read = self.a.store.hydrate_operation

        def hydrate_operation(database_id, operation_id):
            own = next(item for item in markers if item not in earlier)
            if operation_id == own:
                refused.append(operation_id)
                msg = "model: unreadable history"
                raise ValueError(msg)
            return read(database_id, operation_id)

        self.a.store.hydrate_operation = hydrate_operation
        return refused

    def test_versions_that_could_not_be_read_once_do_not_stop_the_change_behind(self):
        first, second, _third = self.takeoffs
        self.a.store.arm("hydrate_operation", ValueError("model: unreadable history"))
        operations = self.unknown_behind_a_drop(
            "lost_reply", (first, 1), (first, 5), (second, 2)
        )
        self.finish(*operations)
        self.assertEqual(
            [self.outcome(operation) for operation in operations],
            [MutationOutcomeStatus.COMMITTED] * 3,
        )
        self.assertEqual((self.x(first), self.x(second)), (5, 2))
        self.assertEqual(self.ui.notices, [])
        self.assertEqual(self.boxes, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def drain_on_unknown(self, fault):

        self.a.next_fault = fault
        self.a.store.go_offline(_SHORT_DROP_SECONDS)
        write = self.edit(self.a, self.takeoffs[0], 7)
        drain = _FileDrain(self, [write])
        self.finish(write)
        return write, drain

    def test_a_file_drain_reports_a_save_whose_commit_is_unknown_as_unconfirmed(
        self,
    ):
        for fault, outcome in (
            ("lost_reply", MutationOutcomeStatus.COMMITTED),
            ("lost_commit", MutationOutcomeStatus.FAILED_BEFORE_COMMIT),
        ):
            with self.subTest(fault=fault):
                if fault != "lost_reply":
                    self.doCleanups()
                    self.setUp()
                write, drain = self.drain_on_unknown(fault)
                self.assertEqual(self.outcome(write), outcome)
                self.assertEqual(
                    drain.results,
                    [
                        (
                            False,
                            SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_SENT_AS_THE_CONNECTION,
                        )
                    ],
                )
                self.assertEqual(drain.broken(self), [])

    def test_closing_during_a_drop_counts_an_unconfirmed_save_as_waiting(self):
        unknown = self.unknown_behind_a_drop(
            "lost_commit", (self.takeoffs[0], 1), seconds=_LEASE_OUTLASTING_SECONDS
        )[0]
        self.assertTrue(self.rounds(lambda: bool(unknown.results), count=5))
        self.assertIsNone(self.outcome(unknown))
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(
            drained,
            [
                (
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
                )
            ],
        )
        self.finish(unknown)
        self.assertEqual(
            self.outcome(unknown), MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )

    def test_a_save_behind_an_unknown_commit_whose_item_changed_is_dropped_alone(
        self,
    ):
        first, second, third = self.takeoffs
        unknown, changed, untouched = self.unknown_behind_a_drop(
            "lost_commit",
            (first, 1),
            (second, 2),
            (third, 3),
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.assertTrue(self.rounds(lambda: bool(unknown.results)))
        self.assertEqual(changed.results, [], "a kept write was answered early")
        self.remote_change(second)
        self.finish(unknown, changed, untouched)
        self.assertEqual(
            self.outcome(unknown), MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )

        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(untouched), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(second), self.x(third)), (REMOTE_X, 3))
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])


class NetworkDropHuntTests(_DropBase):
    def test_seeded_hunt(self):
        """Each seed runs on a fresh pair of computers, so a failing seed
        reproduces on its own."""
        for seed in range(HUNT_SEEDS):
            if seed:
                self.doCleanups()
                self.setUp()
            self.assertEqual(_hunt_one(self, seed), [], f"failing seed {seed}")


class _CloseEvent:
    def __init__(self):
        self.ignored = False

    def ignore(self):
        self.ignored = True

    def accept(self):
        self.ignored = False


class _ClosingWindow:
    """MainWindow's real close path (closeEvent, the shutdown flush and drain
    and the waiting-changes question) over client A's real coordinator. The
    window, the delayed saves, the Shutdown Incomplete box and the final stop
    are recorded; the stop itself is left to the model's cleanup. With `saves`
    the delayed saves are the real ones."""

    def __init__(self, test, client, saves=None):
        self.calls = []
        self.scheduled = []
        self.errors = []
        self.stops = []
        self.held = {}
        self.cancelled = []
        coordinator = client.coordinator
        self.coordinator = coordinator
        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=coordinator.drain_all_mutations_async,
            abandon_close_drain=coordinator.abandon_close_drain,
            saves_still_running=coordinator.saves_still_running,
            writes_waiting_for_reconnect=coordinator.writes_waiting_for_reconnect,
            databases_waiting_for_reconnect=(
                coordinator.databases_waiting_for_reconnect
            ),
            keeps_writes_for_reconnect=coordinator.keeps_writes_for_reconnect,
            reloading=coordinator.reloading,
            request_shutdown=self.stops.append,
            status=coordinator.status,
            request_reload=coordinator.request_reload,
        )

        def cancel_for_file(database_id):
            self.cancelled.append(database_id)
            self.held.pop(database_id, None)

        ended_waits = []
        client.events.subscribe(
            AppEvents.KEPT_WRITES_EXPIRED,
            lambda database_id="": ended_waits.append(database_id),
        )

        deferred = saves or SimpleNamespace(
            begin_shutdown=lambda: None,
            prepare_shutdown=lambda: True,
            abort_shutdown=lambda: self.calls.append("abort"),
            held_count=lambda database_id: self.held.get(database_id, 0),
            cancel_for_file=cancel_for_file,
            hold_file=lambda _database_id: None,
            ended_waits=ended_waits.count,
            lost_settings=lambda: 0,
            databases_with_held_settings=tuple,
            drop_waiting_saves=lambda: None,
            refused_while_closing=lambda: True,
        )
        self.guard = WaitingChangesCloseGuard(collaboration, deferred)
        test.addCleanup(self._discard_guard)
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._shutdown_deferred_callbacks = {}
        window._close_guard = self.guard
        window._deferred_persistence_manager = deferred
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            ),
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=lambda: None
            ),
        )
        window.app_controller = SimpleNamespace(
            get_service=lambda name: (
                collaboration if name == "sql_collaboration_coordinator" else None
            )
        )
        window._detached_plan_windows = lambda: ()
        window.get_mesh_window = lambda: None
        window.hide = lambda: self.calls.append("hide")
        window.show = lambda: self.calls.append("show")
        window.close = self.close
        self.window = window
        for target, value in (
            (
                "show_error",
                lambda _parent, title, message, *_args, **_kwargs: self.errors.append(
                    (title, message)
                ),
            ),
            ("isValid", lambda *_args: True),
        ):
            patcher = patch(f"{_MAIN_WINDOW}.{target}", value)
            patcher.start()
            test.addCleanup(patcher.stop)
        timer = patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: self.scheduled.append(callback),
        )
        timer.start()
        test.addCleanup(timer.stop)

    def _discard_guard(self):
        box = self.guard.prompt
        if box is not None:
            box.done(0)
            shiboken6.delete(box)
        shiboken6.delete(self.guard)

    def close(self):
        event = _CloseEvent()
        MainWindow.closeEvent(self.window, event)
        return event

    def run_scheduled(self):
        while self.scheduled:
            self.scheduled.pop(0)()

    def prompt(self):
        return self.guard.prompt

    def answer(self, label):
        box = self.guard.prompt
        [button] = [button for button in box.buttons() if button.text() == label]
        button.click()

    def asked(self, count):
        return (
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
            if count == 1
            else WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING.format(
                count=count
            )
        )


class ClosingWithWaitingChangesTests(_DropBase):
    """Closing with changes waiting for the connection (2026-12-20). Before,
    the close hid the window at once and waited, unseen, for the reconnect or
    for KEPT_WRITES_MAX_SECONDS (600 s); quitting the hidden app in that time
    lost the changes without a word, since the journal holds no payload."""

    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a)

    def waiting_behind_a_drop(self):
        lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        return kept

    def stopped(self):
        return self.rounds(lambda: bool(self.closing.stops), count=40)

    def test_a_drain_ends_at_once_while_the_writes_wait_for_the_connection(self):
        kept = self.waiting_behind_a_drop()
        self.assertEqual(
            self.a.coordinator.databases_waiting_for_reconnect(),
            (self.a.database_id,),
        )
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 2)
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(
            drained,
            [
                (
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
                )
            ],
        )
        self.assertEqual([op.results for op in kept], [[], []])
        self.assertTrue(self.rounds(lambda: all(op.results for op in kept)))
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.a.coordinator.databases_waiting_for_reconnect(), ())
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 0)

    def test_a_file_drain_still_waits_for_the_reconnect(self):
        kept = self.waiting_behind_a_drop()
        closed = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, _message: closed.append(success)
        )
        self.assertEqual(closed, [False])
        drained = []
        self.a.coordinator.drain_database_mutations_async(
            self.a.database_id,
            lambda success, message: drained.append((success, message)),
        )
        self.rounds(count=3)
        self.assertEqual(drained, [])
        self.assertTrue(self.rounds(lambda: bool(drained)))
        self.assertEqual(drained, [(True, "")])
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)

    def test_a_drop_during_a_closing_drain_ends_it(self):
        _lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(drained, [])
        self.assertTrue(self.rounds(lambda: bool(drained), count=5))
        [(success, message)] = drained
        self.assertFalse(success)
        self.assertEqual(
            message.split("; "),
            [
                SQL_COLLABORATION_COORDINATOR_MESSAGE_A_FILE_OR_NETWORK_ERROR_STOPPED,
                _not_saved(1, SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES),
                SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
            ],
            "the write being sent is reported, the waiting ones wait",
        )
        self.assertEqual([op.results for op in kept], [[], []])

    def test_a_drop_with_no_write_in_flight_ends_the_closing_drain(self):
        """The worker loop stalls past COLLABORATION_STALE_SECONDS while two
        writes are queued and the server stays out of reach: the session ends
        with the writes kept, no reconnect follows, and the closing drain
        must hear about it without any write result."""
        first, second, _third = self.takeoffs
        queued = [self.edit(self.a, first, 5), self.edit(self.a, second, 6)]
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(drained, [])
        self.a.store.go_offline(2 * _LEASE_OUTLASTING_SECONDS)
        self.model.round(seconds=60)
        self.assertNotEqual(self.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(
            drained,
            [
                (
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
                )
            ],
        )
        self.assertEqual([op.results for op in queued], [[], []])
        self.assertTrue(self.rounds(lambda: all(op.results for op in queued)))
        for operation in queued:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)

    def test_closing_during_a_drop_asks_once_and_wait_keeps_the_app_open(self):
        kept = self.waiting_behind_a_drop()
        self.closing.held[self.a.database_id] = 1
        event = self.closing.close()
        self.assertTrue(event.ignored)
        self.assertEqual(self.closing.calls, [], "the window was hidden")
        box = self.closing.prompt()
        self.assertIsNotNone(box, "closing did not ask")
        self.assertEqual(box.text(), self.closing.asked(3))
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT)
        self.assertIsNone(self.closing.prompt())
        self.assertEqual(self.closing.calls, [])
        self.assertEqual(self.closing.scheduled, [])
        self.assertEqual(self.closing.cancelled, [])
        self.assertEqual([op.results for op in kept], [[], []])

        self.assertTrue(self.rounds(lambda: all(op.results for op in kept)))
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.closing.close()
        self.assertIsNone(self.closing.prompt(), "asked again after the reconnect")
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertTrue(self.stopped())
        self.assertEqual(self.closing.errors, [])
        self.assertEqual(self.boxes, [])

    def test_the_connection_coming_back_while_asking_closes_without_asking(self):
        kept = self.waiting_behind_a_drop()
        self.closing.close()
        self.assertIsNotNone(self.closing.prompt())
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        self.closing.guard.refresh()
        self.assertIsNone(self.closing.prompt())
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertTrue(self.stopped())
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(self.takeoffs[1]), self.x(self.takeoffs[2])), (2, 3))
        self.assertEqual(self.closing.errors, [])

    def test_a_new_drop_after_the_reconnect_asks_again(self):
        self.waiting_behind_a_drop()
        self.closing.close()
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        self.closing.guard.refresh()
        self.assertEqual(self.closing.calls, ["hide"])
        _lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 10) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.closing.run_scheduled()
        self.assertTrue(self.rounds(lambda: self.closing.prompt() is not None))
        self.assertEqual(self.closing.stops, [], "closed without asking")
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual([op.results for op in kept], [[], []])

    def test_close_anyway_closes_when_the_wait_ends_with_a_save_still_running(self):
        self.waiting_behind_a_drop()
        self.closing.close()
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        late = self.edit(self.a, self.takeoffs[0], 7)
        self.closing.run_scheduled()
        self.assertEqual((self.closing.stops, late.results), ([], []))
        with self.assertLogs(main_window_module.logger, "WARNING") as logged:
            self.closing.guard._shutdown_timer.timeout.emit()
        self.assertIn(
            main_window_module.MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
            "\n".join(logged.output),
        )
        self.assertEqual(len(self.closing.stops), 1)
        self.assertEqual(self.closing.calls, ["hide"])
        self.assertEqual(self.closing.errors, [])

    def test_a_refused_setting_after_close_anyway_is_logged_and_the_app_closes(self):
        self.waiting_behind_a_drop()
        self.closing.window._deferred_persistence_manager.prepare_shutdown = lambda: (
            False
        )
        self.closing.close()
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        with self.assertLogs(main_window_module.logger, "WARNING") as logged:
            self.closing.run_scheduled()
        self.assertIn(
            main_window_module.MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT,
            logged.records[0].getMessage(),
        )
        self.assertEqual(self.closing.calls, ["hide"])
        self.assertEqual(len(self.closing.stops), 1)
        self.assertEqual(self.closing.errors, [])

    def test_close_anyway_closes_at_once_and_logs_what_was_not_saved(self):
        kept = self.waiting_behind_a_drop()
        before = (self.x(self.takeoffs[1]), self.x(self.takeoffs[2]))
        self.closing.held[self.a.database_id] = 2
        self.closing.close()
        self.assertEqual(self.closing.prompt().text(), self.closing.asked(4))
        with self.assertLogs(_GUARD_LOGGER, "WARNING") as logged:
            self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.assertIn(
            WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED % 4,
            "\n".join(logged.output),
        )
        self.assertEqual(self.closing.cancelled, [self.a.database_id])
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertEqual(len(self.closing.stops), 1, "the close waited")
        self.assertEqual(self.closing.errors, [])
        self.assertEqual([op.results for op in kept], [[], []])
        self.assertEqual((self.x(self.takeoffs[1]), self.x(self.takeoffs[2])), before)

    def test_closing_just_after_the_reconnect_waits_for_the_writes(self):
        kept = self.waiting_behind_a_drop()
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        self.closing.close()
        self.assertIsNone(self.closing.prompt())
        self.closing.run_scheduled()
        self.assertTrue(self.closing.guard._shutdown_timer.isActive())
        self.assertTrue(self.stopped())
        self.assertFalse(self.closing.guard._shutdown_timer.isActive())
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.closing.errors, [])

    def test_a_drop_during_the_closing_flush_brings_back_the_question(self):
        _lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.closing.close()
        self.assertIsNone(self.closing.prompt())
        self.closing.run_scheduled()
        self.assertEqual(self.closing.stops, [])
        self.assertTrue(self.rounds(lambda: self.closing.prompt() is not None))
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual(self.closing.prompt().text(), self.closing.asked(2))
        self.assertEqual(self.closing.errors, [])
        self.assertEqual(self.closing.stops, [])
        self.assertEqual([op.results for op in kept], [[], []])

    def test_repeated_close_requests_ask_once(self):
        self.waiting_behind_a_drop()
        events = [self.closing.close() for _ in range(3)]
        self.assertTrue(all(event.ignored for event in events))
        boxes = [
            widget
            for widget in QtWidgets.QApplication.topLevelWidgets()
            if isinstance(widget, QtWidgets.QMessageBox) and widget.isVisible()
        ]
        self.assertEqual(boxes, [self.closing.prompt()])
        self.assertEqual(self.closing.calls, [])
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.closing.close()
        self.closing.run_scheduled()
        self.assertEqual(len(self.closing.stops), 1)
        self.assertEqual(self.closing.calls.count("hide"), 1)

    def test_the_close_never_waits_longer_than_the_bound(self):
        self.edit(self.a, self.takeoffs[0], 1)
        self.closing.close()
        self.closing.run_scheduled()
        self.assertEqual(self.closing.stops, [])
        self.closing.guard._shutdown_timer.timeout.emit()
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual(
            self.closing.errors,
            [
                (
                    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
                    MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
                )
            ],
        )
        self.assertTrue(self.rounds(count=3))
        self.assertEqual(self.closing.stops, [], "a late drain closed the app")
        self.closing.close()
        self.closing.run_scheduled()
        self.assertTrue(self.stopped())

    def test_the_bound_is_stated_in_seconds(self):
        self.assertEqual(self.closing.guard._shutdown_timer.interval(), 30_000)


class ClosingWithDelayedSettingsTests(_SharedSettingsBase):
    """2026-12-26: closing with a page setting that cannot be sent at that
    moment, over the real delayed saves and the real write service."""

    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a, self.saves)

    def invert(self):
        self.window.toggle_page_invert(True)
        self.saves._timer.stop()

    def reload_with_a_waiting_setting(self):
        self.a.reconciliation.fail_next.append(("local", "refuse"))
        self.edit(self.a, self.takeoffs[0], 5)
        self.invert()
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        self.assertEqual(self.a.coordinator.databases_waiting_for_reconnect(), ())

    def close_and_wait(self):
        self.closing.close()
        self.closing.run_scheduled()
        self.rounds(lambda: bool(self.closing.stops or self.closing.errors), count=40)

    def test_a_close_during_a_reload_asks_waits_for_it_and_saves_the_setting(self):
        self.reload_with_a_waiting_setting()
        self.closing.close()
        self.assertEqual(self.closing.calls, [])
        sessions = set()

        def answered():
            self.closing.guard.refresh()
            if self.closing.prompt() is None:
                return True
            self.assertIn("being reloaded", self.closing.prompt().text())
            sessions.add(bool(self.a.coordinator.databases_waiting_for_reconnect()))
            return False

        self.assertFalse(answered())
        self.assertTrue(self.rounds(answered))
        self.assertEqual(sessions, {False, True})
        self.closing.run_scheduled()
        self.assertTrue(self.rounds(lambda: bool(self.closing.stops)))
        self.assertEqual(self.closing.errors, [])
        self.assertEqual(self.stored("page", _PAGE, "invert"), (True,))

    def test_a_connection_lost_during_a_reload_is_named(self):
        self.reload_with_a_waiting_setting()
        self.closing.close()
        self.assertIn("being reloaded", self.closing.prompt().text())
        self.a.store.go_offline(5)
        self.a.store.arm("start_session", OSError(10054, "model network drop"))
        self.assertTrue(
            self.rounds(lambda: self.a.state() == SynchronizationState.DISCONNECTED)
        )
        self.closing.guard.refresh()
        self.assertIn(
            "connection to the database was lost", self.closing.prompt().text()
        )

    def test_a_connection_lost_after_a_finished_reload_is_named(self):
        self.reload_with_a_waiting_setting()
        self.assertTrue(
            self.rounds(lambda: self.a.state() == SynchronizationState.HEALTHY)
        )
        self.saves.flush()
        self.assertTrue(
            self.rounds(lambda: self.stored("page", _PAGE, "invert") == (True,))
        )
        self.window.toggle_page_invert(False)
        self.saves._timer.stop()
        self.drop(_LEASE_OUTLASTING_SECONDS)
        self.assertTrue(self.rounds(self.a.coordinator.databases_waiting_for_reconnect))
        self.closing.close()
        self.assertIn(
            "connection to the database was lost", self.closing.prompt().text()
        )

    def test_close_anyway_during_a_reload_closes_at_once_and_logs_the_setting(self):
        self.reload_with_a_waiting_setting()
        self.closing.close()
        waiting = self.closing.guard.waiting_count()
        with self.assertLogs(_GUARD_LOGGER, "WARNING") as logged:
            self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.assertEqual(
            [record.getMessage() for record in logged.records],
            [
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_THE_DATABASE_WAS_NOT
                % waiting
            ],
        )
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertTrue(self.rounds(lambda: bool(self.closing.stops)))
        self.assertEqual(self.closing.errors, [])
        self.assertEqual(self.stored("page", _PAGE, "invert"), (False,))

    def test_a_database_gone_without_a_dropped_connection_is_told_before_closing(self):
        self.invert()
        self.a.store.arm("heartbeat", DatabaseCatalogError("database is gone"))
        self.model.tick(30)
        self.assertTrue(self.rounds(lambda: not self.a.worker_alive()))
        self.rounds(count=2)
        self.assertEqual(self.ui.notices.count(SETTING_NOT_SAVED), 1)
        self.assertEqual(self.shown(_PAGE, "invert"), (False,))
        self.closing.close()
        self.assertIsNone(self.closing.prompt())
        self.closing.run_scheduled()
        self.assertEqual(len(self.closing.stops), 1)

    def test_a_setting_blocked_by_a_bid_lock_is_told_once_and_the_next_close_works(
        self,
    ):
        self.invert()
        self.data.is_current_bid_locked = lambda: True
        self.close_and_wait()
        self.assertEqual(
            self.closing.errors,
            [
                (
                    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
                    main_window_module.MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT,
                )
            ],
        )
        self.assertEqual(self.closing.stops, [])
        self.assertEqual(self.closing.calls, ["hide", "show"])
        self.assertEqual(self.shown(_PAGE, "invert"), (False,))
        self.closing.errors.clear()
        self.close_and_wait()
        self.assertEqual((self.closing.errors, len(self.closing.stops)), ([], 1))

    def test_a_page_view_blocked_by_a_bid_lock_does_not_stop_the_close(self):
        self.saves.schedule_page_view_state(
            self.a.database_id, self.sql_1.bid_uid, _PAGE, 1.0, 2.0, 3.0
        )
        self.data.is_current_bid_locked = lambda: True
        self.close_and_wait()
        self.assertEqual((self.closing.errors, len(self.closing.stops)), ([], 1))


class _SlowWriter:
    """Every write of client A as it reaches the database: when it starts, when
    it ends, and how many ran at once. The save named by hold() stays in the
    worker's own thread until let_go(), then commits or ends as `ending` says."""

    def __init__(self, test):
        self.test = test
        self.log = []
        self.running = 0
        self.most_at_once = 0
        self.held = None
        self.ending = None
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.guard = threading.Lock()
        self.commit = test.model.database.commit
        test.model.database.commit = self.write
        test.addCleanup(self.gate.set)

    def hold(self, operation, ending=None):
        self.held = operation.operation_id
        self.ending = ending
        self.entered.clear()
        self.gate.clear()

    def write(self, session_id, request, *args, **kwargs):
        operation = self.test.a.operations.get(request.operation_id)
        name = "other" if operation is None else operation.name
        with self.guard:
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
            self.log.append(f"start {name}")
        try:
            if request.operation_id == self.held:
                self.entered.set()
                self.gate.wait(_HELD_SAVE_SECONDS)
                if self.ending is not None:
                    raise self.ending
            return self.commit(session_id, request, *args, **kwargs)
        finally:
            with self.guard:
                self.running -= 1
                self.log.append(f"end {name}")

    def started(self):
        return [entry[6:] for entry in self.log if entry.startswith("start ")]

    def begin(self):
        """The worker takes the held save and stays in it."""
        client = self.test.a
        client.runtime().command_event.grant()
        self.test.assertTrue(self.entered.wait(_HELD_SAVE_SECONDS))
        client.pump()

    def let_go(self, *, pump=True):
        """Until the worker waits again or, after some failures, has ended."""
        runtime = self.test.a.runtime()

        def resting():
            return runtime.command_event.is_parked() or not runtime.thread.is_alive()

        self.gate.set()
        deadline = time.monotonic() + _HELD_SAVE_SECONDS
        while not resting() and time.monotonic() < deadline:
            if pump:
                self.test.a.pump()
            time.sleep(0.0005)
        self.test.assertTrue(resting())


def _driver_error(state, native_code):
    return SqlInfrastructureError(
        classify_pyodbc_error(
            RuntimeError(state, f"[{state}] model driver error ({native_code})")
        )
    )


_FAILURES_THE_SESSION_SURVIVES = (
    (_driver_error("HYT00", 0), SQL_ERRORS_MESSAGE_THE_SQL_SERVER_CONNECTION_TIMED_OUT),
    (_driver_error("08S01", 10054), SQL_ERRORS_MESSAGE_THE_SQL_SERVER_COULD_NOT_BE),
    (
        _driver_error("40001", 1205),
        SQL_ERRORS_MESSAGE_SQL_SERVER_RETURNED_AN_UNEXPECTED_ERROR,
    ),
    (
        RuntimeError("model failure"),
        SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
    ),
    (
        ValueError("model value refused"),
        SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
    ),
    (ModelRefusal(MutationOutcomeStatus.REJECTED, "model refusal"), "model refusal"),
)


class _AbandonedCloseMixin:
    def slow_save_line(self):
        return any(
            label.text() == "Waiting for a save to finish" and not label.isHidden()
            for label in self.ui.panel.findChildren(QtWidgets.QLabel)
        )

    def give_up(self):
        self.closing.close()
        self.closing.run_scheduled()
        self.closing.guard._shutdown_timer.timeout.emit()
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual(self.closing.stops, [])


class EditsAfterAnAbandonedCloseTests(_AbandonedCloseMixin, _DropBase):
    """2026-12-23: a close gave up after 30 seconds on a save that is still
    running. The window is back and takes edits at once; they wait behind the
    slow save and reach the writer one at a time, in order."""

    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a)
        self.writer = _SlowWriter(self)

    def slow(self, ending=None):
        operation = self.edit(self.a, self.takeoffs[0], 1)
        self.writer.hold(operation, ending)
        self.writer.begin()
        self.give_up()
        return operation

    def names(self, *indexes):
        return [f"edit {self.takeoffs[index]}" for index in indexes]

    def finish(self, *operations):
        self.assertTrue(self.rounds(lambda: all(map(self.outcome, operations))))
        self.assertTrue(self.healthy())

    def test_edits_wait_behind_the_running_save_and_are_sent_in_order(self):
        slow = self.slow()
        later = [
            self.edit(self.a, self.takeoffs[index], x)
            for index, x in ((1, 2), (2, 3), (1, 4))
        ]
        self.a.pump()
        self.assertTrue(self.slow_save_line())
        self.assertEqual(self.writer.log, ["start " + self.names(0)[0]])
        self.assertEqual([op.results for op in later], [[], [], []])
        self.writer.let_go()
        self.finish(slow, *later)
        self.assertEqual(self.writer.started(), self.names(0, 1, 2, 1))
        self.assertEqual(self.writer.most_at_once, 1)
        self.assertEqual(
            {self.outcome(op) for op in (slow, *later)},
            {MutationOutcomeStatus.COMMITTED},
        )
        self.assertEqual([self.x(uid) for uid in self.takeoffs], [1, 4, 3])
        self.assertFalse(self.slow_save_line())
        self.assertEqual(self.boxes, [])

    def test_a_failing_slow_save_does_not_stop_the_edits_behind_it(self):
        endings = (
            RuntimeError("model failure"),
            ModelRefusal(MutationOutcomeStatus.REJECTED, "model rejection"),
            OSError(10054, "model connection reset"),
            _driver_error("HYT00", 0),
            _driver_error("08S01", 10054),
            _driver_error("40001", 1205),
        )
        first, second, third = self.takeoffs
        for turn, ending in enumerate(endings, 1):
            with self.subTest(ending=repr(ending)):
                before = self.x(first)
                self.writer.log.clear()
                self.closing.calls.clear()
                slow = self.edit(self.a, first, 100 + turn)
                self.writer.hold(slow, ending)
                self.writer.begin()
                self.give_up()
                shown = self.slow_save_line()
                later = [
                    self.edit(self.a, second, 200 + turn),
                    self.edit(self.a, third, 300 + turn),
                ]
                self.writer.let_go()
                self.finish(slow, *later)
                self.assertNotEqual(self.outcome(slow), MutationOutcomeStatus.COMMITTED)
                self.assertEqual(
                    [self.outcome(op) for op in later],
                    [MutationOutcomeStatus.COMMITTED] * 2,
                )
                self.assertEqual(self.writer.started(), self.names(0, 1, 2))
                self.assertEqual(self.writer.most_at_once, 1)
                self.assertEqual(
                    [self.x(uid) for uid in self.takeoffs],
                    [before, 200 + turn, 300 + turn],
                )
                self.assertEqual((shown, self.slow_save_line()), (True, False))

    def fail_a_save(self, ending, *, abandoned, sidebar=False):
        """The held save of the first takeoff fails with `ending`, with or
        without a close that gave up on it; a sidebar write or a plan edit."""
        self.boxes.clear()
        self.closing.calls.clear()
        before = self.x(self.takeoffs[0])
        operation = self.edit(self.a, self.takeoffs[0], 987654)
        if sidebar:
            operation.results_hook = self.ui.present_sidebar
        self.writer.hold(operation, ending)
        self.writer.begin()
        if abandoned:
            self.give_up()
        with self.assertLogs(_COORDINATOR_LOGGER, "WARNING") as logs:
            logging.getLogger(_COORDINATOR_LOGGER).warning("start")
            self.writer.let_go()
            self.assertTrue(self.rounds(lambda: self.outcome(operation)))
        self.assertNotEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(self.takeoffs[0]), before)
        reported = [
            record.getMessage()
            for record in logs.records
            if record.getMessage().startswith(
                f"SQL mutation {operation.operation_id} ("
            )
        ]
        self.assertNotIn("987654", "".join(logs.output))
        return reported

    def assert_only_a_notice(self, ending, notice):
        reported = self.fail_a_save(ending, abandoned=True)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.notice(), notice)
        self.assertEqual(len(reported), 1)
        self.assertFalse(self.slow_save_line())
        self.assertEqual(self.a.coordinator._outlasted_a_close, set())

    def test_a_failed_slow_save_is_reported_in_the_status_bar_not_in_a_box(self):
        for ending, reason in _FAILURES_THE_SESSION_SURVIVES:
            with self.subTest(ending=repr(ending)):
                self.assert_only_a_notice(
                    ending, NOT_SAVED_NOTICE.format(reason=reason)
                )
                self.assertTrue(self.healthy())
            self.ui.panel.unsaved_change_label.clear_notice()

    def test_a_slow_save_cut_off_by_the_network_is_reported_in_the_status_bar(self):
        self.assert_only_a_notice(
            OSError(10054, "model connection reset"),
            LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
        )

    def test_a_slow_save_without_permission_is_reported_in_the_status_bar(self):
        ending = _driver_error("42000", 229)
        self.assert_only_a_notice(ending, NOT_SAVED_NOTICE.format(reason=ending))

    def test_a_slow_save_breaking_a_data_rule_is_reported_in_the_status_bar(self):
        ending = _driver_error("23000", 547)
        self.assert_only_a_notice(ending, NOT_SAVED_NOTICE.format(reason=ending))

    def test_a_slow_save_found_missing_after_the_reconnect_is_reported_the_same_way(
        self,
    ):
        reported = self.fail_a_save(
            ModelRefusal(
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN, "model commit unknown"
            ),
            abandoned=True,
        )
        self.assertEqual(self.boxes, [])
        self.assertIn(
            LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
            self.ui.notices,
        )
        self.assertEqual(len(reported), 1)

    def notice(self):
        label = self.ui.panel.unsaved_change_label
        return "" if label.isHidden() else label.text()

    def test_a_slow_save_that_needs_a_sign_in_still_opens_its_box(self):
        reported = self.fail_a_save(
            _driver_error("28000", 18456), abandoned=True, sidebar=True
        )
        self.assertEqual((len(self.boxes), reported), (1, []))
        self.assertEqual(self.a.state(), SynchronizationState.CREDENTIAL_REQUIRED)

    def test_a_save_refused_by_a_missing_database_asks_for_no_sign_in(self):
        ending = _refused_login(_DATABASE_GONE)
        slow = self.slow(ending)
        slow.results_hook = self.ui.present_sidebar
        behind = self.edit(self.a, self.takeoffs[1], 40)
        before = self.x(self.takeoffs[0])
        self.writer.let_go()
        self.assertTrue(
            self.rounds(lambda: self.outcome(slow) and self.outcome(behind))
        )
        self.assertEqual(self.outcome(slow), MutationOutcomeStatus.FAILED_BEFORE_COMMIT)
        self.assertEqual(self.outcome(behind), MutationOutcomeStatus.COMMITTED)
        self.assertEqual([self.x(uid) for uid in self.takeoffs[:2]], [before, 40])
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.notice(), NOT_SAVED_NOTICE.format(reason=ending))
        self.assertTrue(self.healthy())

    def test_a_slow_plan_edit_that_needs_a_sign_in_is_told_in_the_status_bar(self):
        ending = _driver_error("28000", 18456)
        self.fail_a_save(ending, abandoned=True)
        self.assertEqual(self.a.state(), SynchronizationState.CREDENTIAL_REQUIRED)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.notice(), NOT_SAVED_NOTICE.format(reason=ending))

    def lose_the_edits_behind(self, ending, count, *, sidebar=False):
        slow = self.slow(ending)
        later = [self.edit(self.a, uid, 40) for uid in self.takeoffs[1 : 1 + count]]
        if sidebar:
            for operation in (slow, *later):
                operation.results_hook = self.ui.present_sidebar
        before = [self.x(uid) for uid in self.takeoffs]
        self.writer.let_go()
        self.assertTrue(
            self.rounds(lambda: all(map(self.outcome, (slow, *later))), count=20)
        )
        self.rounds(count=3)
        self.assertEqual(
            {self.outcome(op) for op in later},
            {MutationOutcomeStatus.CANCELLED_BEFORE_START},
        )
        self.assertEqual([self.x(uid) for uid in self.takeoffs], before)

    def test_edits_lost_behind_a_save_without_permission_are_told(self):
        """The database turns read-only, which clears ordinary notices."""
        ending = _driver_error("42000", 229)
        for sidebar in (False, True):
            for count in (1, 2):
                with self.subTest(sidebar=sidebar, count=count):
                    self._start_again()
                    self.lose_the_edits_behind(ending, count, sidebar=sidebar)
                    self.assertEqual(self.a.state(), SynchronizationState.READ_ONLY)
                    self.assertEqual(self.boxes, [])
                    self.assertEqual(
                        self.notice(),
                        MORE_NOT_SAVED.format(
                            message=NOT_SAVED_NOTICE.format(reason=ending)
                        ),
                    )

    def test_edits_lost_behind_a_failed_sign_in_are_told_with_a_true_reason(self):
        ending = _driver_error("28000", 18456)
        stopped = NOT_SAVED_NOTICE.format(reason=ending)
        for count, notice in (
            (1, stopped),
            (2, MORE_NOT_SAVED.format(message=stopped)),
        ):
            with self.subTest(count=count):
                self._start_again()
                self.lose_the_edits_behind(ending, count, sidebar=True)
                self.assertEqual(
                    self.a.state(), SynchronizationState.CREDENTIAL_REQUIRED
                )
                self.assertEqual(len(self.boxes), 1)
                self.assertEqual(self.notice(), notice)

    def _start_again(self):
        self.doCleanups()
        self.setUp()

    def test_a_slow_save_refused_by_a_lost_session_is_told_in_the_status_bar(self):
        reason = "The SQL session is no longer valid."
        reported = self.fail_a_save(
            ModelRefusal(
                MutationOutcomeStatus.CONFLICT,
                reason,
                SynchronizationConflict(
                    self.a.database_id,
                    entity("takeoff", self.takeoffs[0]),
                    reason,
                    kind=SynchronizationConflictKind.SESSION,
                ),
            ),
            abandoned=True,
            sidebar=True,
        )
        self.assertEqual((self.boxes, self.conflict_dialogs, reported), ([], [], []))
        self.assertEqual(self.notice(), NOT_SAVED_NOTICE.format(reason=reason))
        self.assertTrue(self.ui.panel.reload_offered())

    def test_the_same_failures_open_their_box_when_no_close_was_given_up(self):
        for ending, _reason in _FAILURES_THE_SESSION_SURVIVES:
            with self.subTest(ending=repr(ending)):
                reported = self.fail_a_save(ending, abandoned=False, sidebar=True)
                self.assertEqual((len(self.boxes), reported), (1, []))
                self.assertTrue(self.healthy())

    def test_the_same_plan_edits_are_told_when_no_close_was_given_up(self):
        for ending, reason in _FAILURES_THE_SESSION_SURVIVES:
            with self.subTest(ending=repr(ending)):
                self.ui.panel.unsaved_change_label.clear_notice()
                reported = self.fail_a_save(ending, abandoned=False)
                self.assertEqual((self.boxes, reported), ([], []))
                self.assertEqual(self.notice(), NOT_SAVED_NOTICE.format(reason=reason))
                self.assertTrue(self.healthy())

    def test_an_edit_made_after_the_abandoned_close_keeps_its_box(self):
        slow = self.slow()
        later = self.edit(self.a, self.takeoffs[1], 5)
        self.writer.let_go()
        self.assertTrue(self.rounds(lambda: self.outcome(slow)))
        self.assertEqual(self.boxes, [])
        self.assertTrue(self.rounds(lambda: self.outcome(later)))
        self.fail_a_save(RuntimeError("model failure"), abandoned=False, sidebar=True)
        self.assertEqual(len(self.boxes), 1)

    def keep_the_reload(self, how):
        """The slow save commits, but its result cannot be shown."""
        slow = self.slow()
        self.a.reconciliation.fail_next.append(("local", how))
        return slow

    def test_edits_behind_a_save_that_could_not_be_shown_are_sent_after_the_reload(
        self,
    ):
        for how in ("raise", "refuse", "surface"):
            with self.subTest(how=how):
                self.closing.calls.clear()
                self.writer.log.clear()
                self.boxes.clear()
                slow = self.keep_the_reload(how)
                first, second, third = self.takeoffs
                later = [
                    self.edit(self.a, uid, x)
                    for uid, x in ((second, 21), (first, 22), (third, 23))
                ]
                self.writer.let_go()
                self.finish(slow, *later)
                self.assertEqual(
                    [self.outcome(op) for op in (slow, *later)],
                    [MutationOutcomeStatus.COMMITTED] * 4,
                )
                self.assertEqual(self.writer.started(), self.names(0, 1, 0, 2))
                self.assertEqual([self.x(uid) for uid in self.takeoffs], [22, 21, 23])
                self.assertEqual((self.boxes, self.conflict_dialogs), ([], []))
        self.assertTrue(self.model.settle())
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(convergence_violations(self.model), [])

    def test_an_edit_whose_item_changed_during_the_reload_is_dropped_alone(self):
        slow = self.keep_the_reload("refuse")
        _first, second, third = self.takeoffs
        changed = self.edit(self.a, second, 21)
        free = self.edit(self.a, third, 23)
        self.remote_change(second)
        self.writer.let_go()
        self.finish(slow, changed, free)
        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(free), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(second), self.x(third)), (REMOTE_X, 23))
        self.assertIn(
            CHANGED_ELSEWHERE_NOTICE.format(item=TAKEOFF_LABEL), self.ui.notices
        )
        self.assertEqual((self.boxes, self.conflict_dialogs), ([], []))

    def test_edits_are_kept_while_the_reload_itself_has_to_be_repeated(self):
        slow = self.keep_the_reload("refuse")
        later = self.edit(self.a, self.takeoffs[1], 21)
        self.a.reconciliation.fail_next.extend([("full", "refuse")] * 2)
        self.writer.let_go()
        self.finish(slow, later)
        self.assertEqual(self.a.reconciliation.fail_next, [])
        self.assertEqual(self.outcome(later), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(self.takeoffs[1]), 21)
        self.assertEqual(self.boxes, [])

    def test_a_later_reload_for_another_reason_cancels_the_edits_as_before(self):
        shown = self.keep_the_reload("refuse")
        self.writer.let_go()
        self.finish(shown)
        self.assertTrue(self.model.settle())
        later = self.edit(self.a, self.takeoffs[1], 32)
        self.a.coordinator.enter_conflict(self.a.database_id, "model conflict")
        self.assertTrue(self.rounds(lambda: self.outcome(later)))
        self.assertEqual(
            self.outcome(later), MutationOutcomeStatus.CANCELLED_BEFORE_START
        )

    def test_edits_kept_for_a_reload_that_never_succeeds_end_after_the_limit(self):
        slow = self.keep_the_reload("refuse")
        later = self.edit(self.a, self.takeoffs[1], 21)
        self.a.reconciliation.fail_next.extend([("full", "refuse")] * 50)
        self.writer.let_go()
        self.assertTrue(self.rounds(lambda: self.outcome(later), count=700))
        self.assertEqual(
            self.outcome(later), MutationOutcomeStatus.CANCELLED_BEFORE_START
        )
        self.assertEqual(
            later.results[-1].message,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN,
        )
        self.assertFalse(later.results[-1].connection_lost)
        self.assertIsNone(self.outcome(slow))
        self.assertEqual(self.boxes, [])
        self.assertNotEqual(self.x(self.takeoffs[1]), 21)
        self.assertEqual(self.a.state(), SynchronizationState.RECONCILIATION_REQUIRED)
        self.assertEqual(
            self.notice(),
            NOT_SAVED_NOTICE.format(
                reason=SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN
            ),
        )

    def edit_behind_a_needed_reload(self):
        self.keep_the_reload("refuse")
        later = self.edit(self.a, self.takeoffs[1], 21)
        refusals = [("full", "refuse")] * 50
        self.a.reconciliation.fail_next.extend(refusals)
        self.writer.let_go()
        self.assertTrue(
            self.rounds(
                lambda: (
                    self.a.state() == SynchronizationState.RECONCILIATION_REQUIRED
                    and len(self.a.reconciliation.fail_next) < len(refusals)
                )
            )
        )
        self.rounds(lambda: False, count=60)
        self.a.reconciliation.fail_next.clear()
        self.rounds(lambda: False, count=20)
        self.assertEqual(self.a.state(), SynchronizationState.RECONCILIATION_REQUIRED)
        return later

    def test_a_close_while_a_reload_is_needed_offers_it_and_saves_the_edits(self):
        later = self.edit_behind_a_needed_reload()
        self.closing.stops.clear()
        self.closing.close()
        self.closing.run_scheduled()
        self.assertIn("the database must be reloaded", self.closing.prompt().text())
        self.assertIsNone(self.outcome(later))
        self.closing.answer("Reload")
        self.finish(later)
        self.assertEqual(self.outcome(later), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(self.takeoffs[1]), 21)
        self.assertEqual((self.closing.stops, self.boxes), ([], []))

    def unload_and_answer(self, label):
        """The real file handler and close question; returns the unloaded files."""
        client, unloaded, questions = self.a, [], []
        entry = FileEntry.for_descriptor(
            client.capabilities._registry.resolve(client.database_id), is_checked=True
        )

        def unload(path):
            unloaded.append(path)
            client.free()
            client.events.publish(AppEvents.FILE_UNLOADED, file_path=path)
            return True

        def press(box):
            questions.append(box.text())
            [button] = [b for b in box.buttons() if b.text() == label]
            button.click()

        handler = file_operation_module.FileOperationHandler(
            None,
            None,
            client.events,
            SimpleNamespace(file_entries=[entry], update_entries=lambda _entries: None),
            file_operation_module.FileOperationHandlerServices(
                cleanup_deleted_files_use_case=None,
                file_loading_service=SimpleNamespace(is_loaded=lambda _path: True),
                working_directory_service=None,
                unload_file_fn=unload,
                deferred_persistence_manager=SimpleNamespace(
                    hold_until_unloaded=lambda _path: None,
                    cancel_for_file=lambda _path: None,
                ),
                ui_access_manager=None,
                sql_collaboration_coordinator=client.coordinator,
                close_guard=self.closing.guard,
            ),
            make_workspace_state_model(),
        )
        with patch.object(QtWidgets.QMessageBox, "exec", press):
            handler.unload_file_path(client.database_id)
        [question] = questions
        self.assertIn("is waiting to be saved because the database must be", question)
        return unloaded

    def test_an_unload_while_a_reload_is_needed_offers_it_and_saves_the_edit(self):
        later = self.edit_behind_a_needed_reload()
        self.assertEqual(self.unload_and_answer("Reload"), [])
        self.finish(later)
        self.assertEqual(self.outcome(later), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(self.takeoffs[1]), 21)
        self.assertEqual(self.boxes, [])

    def test_unload_anyway_while_a_reload_is_needed_never_sends_the_edit(self):
        later = self.edit_behind_a_needed_reload()
        self.assertEqual(self.unload_and_answer("Unload Anyway"), [self.a.database_id])
        self.assertTrue(
            self.a.dispatcher.pump_until(
                lambda: self.outcome(later) and not self.a.coordinator._database_drains,
                10,
            )
        )
        self.assertEqual(
            self.outcome(later), MutationOutcomeStatus.CANCELLED_BEFORE_START
        )
        self.assertNotEqual(self.x(self.takeoffs[1]), 21)
        self.assertEqual(self.a.coordinator._unsaved_writes, {})
        self.assertEqual(self.boxes, [])

    def test_a_drop_after_the_failed_reload_is_named_as_the_reason(self):
        self.keep_the_reload("refuse")
        later = self.edit(self.a, self.takeoffs[1], 21)
        self.writer.let_go()
        self.a.store.arm("start_session", OSError(10054, "model network drop"))
        self.a.store.go_offline(_SHORT_DROP_SECONDS)
        with patch.object(coordinator_module, "KEPT_WRITES_MAX_SECONDS", 1.0):
            self.assertTrue(self.rounds(lambda: self.outcome(later)))
        self.assertEqual(
            later.results[-1].message,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
        )
        self.assertTrue(later.results[-1].connection_lost)

    def test_edits_lost_after_the_limit_without_a_close_share_one_notice(self):
        first, second, third = self.takeoffs
        for sidebar in (False, True):
            with self.subTest(sidebar=sidebar):
                self._start_again()
                shown = self.edit(self.a, first, 1)
                self.writer.hold(shown)
                self.writer.begin()
                self.a.reconciliation.fail_next.append(("local", "refuse"))
                self.a.reconciliation.fail_next.extend([("full", "refuse")] * 50)
                lost = [self.edit(self.a, uid, 21) for uid in (second, third)]
                if sidebar:
                    for operation in lost:
                        operation.results_hook = self.ui.present_sidebar
                self.writer.let_go()
                self.assertTrue(
                    self.rounds(
                        lambda lost=lost: all(map(self.outcome, lost)), count=700
                    )
                )
                self.assertEqual(self.boxes, [])
                self.assertEqual(
                    self.notice(),
                    MORE_NOT_SAVED.format(
                        message=NOT_SAVED_NOTICE.format(
                            reason=SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN
                        )
                    ),
                )

    def test_an_edit_of_an_item_the_failed_save_would_have_created_is_reported(self):
        created = ("takeoff", "4711")
        slow = self.a.submit(
            "create",
            (entity(*created),),
            [("create", created, {"x": 1})],
            cache_checked=True,
        )
        self.writer.hold(slow, RuntimeError("model failure"))
        self.writer.begin()
        self.give_up()
        dependent = self.edit(self.a, created[1], 5)
        free = self.edit(self.a, self.takeoffs[1], 6)
        self.writer.let_go()
        self.finish(slow, dependent, free)
        self.assertNotIn(created, self.model.database.rows)
        self.assertNotEqual(self.outcome(dependent), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(len(dependent.results), 1)
        self.assertTrue(dependent.results[0].message)
        self.assertEqual(self.outcome(free), MutationOutcomeStatus.COMMITTED)

    def test_edits_of_the_item_another_session_changed_are_dropped_alone(self):
        first, second, _third = self.takeoffs
        slow = self.edit(self.a, first, 1)
        conflict = "The item changed in another session."
        self.writer.hold(
            slow,
            ModelRefusal(
                MutationOutcomeStatus.CONFLICT,
                conflict,
                SynchronizationConflict(
                    self.a.database_id, entity("takeoff", first), conflict
                ),
            ),
        )
        self.writer.begin()
        self.give_up()
        same = self.edit(self.a, first, 2)
        other = self.edit(self.a, second, 3)
        self.writer.let_go()
        self.finish(slow, same, other)
        self.assertEqual(self.writer.started(), self.names(0, 1))
        self.assertEqual(self.outcome(same), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(other), MutationOutcomeStatus.COMMITTED)
        self.assertIn(
            CHANGED_ELSEWHERE_NOTICE.format(item=TAKEOFF_LABEL), self.ui.notices
        )
        self.assertEqual((self.boxes, self.conflict_dialogs), ([], []))

    def test_a_save_that_outlasts_the_session_keeps_the_edits_behind_it(self):
        slow = self.slow()
        first, second, _third = self.takeoffs
        later = [self.edit(self.a, first, 7), self.edit(self.a, second, 8)]
        self.model.clock.now += _LEASE_OUTLASTING_SECONDS
        self.writer.let_go()
        self.finish(slow, *later)
        self.assertEqual(
            [self.outcome(op) for op in (slow, *later)],
            [MutationOutcomeStatus.COMMITTED] * 3,
        )
        self.assertEqual(self.writer.started(), self.names(0, 0, 1))
        self.assertEqual((self.x(first), self.x(second)), (7, 8))
        self.assertFalse(self.slow_save_line())

    def test_the_answer_of_a_long_save_may_arrive_while_the_session_is_replaced(self):
        slow = self.slow()
        first, second, _third = self.takeoffs
        later = [self.edit(self.a, first, 7), self.edit(self.a, second, 8)]
        self.model.clock.now += _LEASE_OUTLASTING_SECONDS
        self.a.store.go_offline(_SHORT_DROP_SECONDS)
        self.writer.let_go(pump=False)
        self.assertEqual(slow.results, [])
        self.a.pump()
        self.finish(slow, *later)
        self.assertEqual(
            [self.outcome(op) for op in (slow, *later)],
            [MutationOutcomeStatus.COMMITTED] * 3,
        )
        self.assertEqual((self.x(first), self.x(second)), (7, 8))
        self.assertFalse(self.slow_save_line())

    def test_a_save_whose_commit_is_unknown_ends_the_line_and_keeps_the_edits(self):
        self.a.next_fault = "lost_reply"
        unknown = self.slow()
        behind = self.edit(self.a, self.takeoffs[1], 4)
        self.assertTrue(self.slow_save_line())
        self.a.store.go_offline(_SHORT_DROP_SECONDS)
        self.writer.let_go()
        self.a.pump()
        self.assertIsNone(self.outcome(unknown))
        self.assertFalse(self.slow_save_line())
        self.finish(unknown, behind)
        self.assertEqual(self.outcome(unknown), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(behind), MutationOutcomeStatus.COMMITTED)
        self.assertEqual([self.x(uid) for uid in self.takeoffs[:2]], [1, 4])

    def test_a_second_close_waits_for_the_running_save_and_the_edits(self):
        slow = self.slow()
        later = [self.edit(self.a, uid, 9) for uid in self.takeoffs[1:]]
        self.closing.close()
        self.closing.run_scheduled()
        self.assertTrue(self.closing.guard._shutdown_timer.isActive())
        self.a.pump()
        self.assertEqual(self.closing.stops, [])
        self.assertTrue(self.slow_save_line())
        self.writer.let_go()
        self.a.pump()
        self.assertEqual(self.closing.stops, [])
        self.assertTrue(self.rounds(lambda: bool(self.closing.stops)))
        self.assertEqual(self.writer.started(), self.names(0, 1, 2))
        for operation in (slow, *later):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(len(self.closing.stops), 1)
        self.assertEqual(len(self.closing.errors), 1)

    def test_the_slow_save_of_one_session_blocks_no_edit_of_another(self):
        """The other session edits the item that waits behind the slow save;
        nothing of the abandoned close holds a lock on it, and the waiting
        edit is dropped as changed elsewhere."""
        slow = self.slow()
        waiting = self.edit(self.a, self.takeoffs[2], 30)
        other = self.edit(self.b, self.takeoffs[2], 40)
        self.assertTrue(self.rounds(lambda: bool(other.results), skip=(self.a,)))
        self.assertEqual(self.outcome(other), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((slow.results, waiting.results), ([], []))
        self.assertTrue(self.slow_save_line())
        self.writer.let_go()
        self.finish(slow, waiting)
        self.assertEqual(self.outcome(slow), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(waiting), MutationOutcomeStatus.CONFLICT)
        self.assertEqual([self.x(uid) for uid in self.takeoffs[::2]], [1, 40])


class SettingsAfterAnAbandonedCloseTests(_AbandonedCloseMixin, _SharedSettingsBase):
    """The same with page settings, which have no edit lock: an edit of the
    setting or group the slow save failed to store is compared first."""

    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a)
        self.writer = _SlowWriter(self)

    not_saved = NOT_SAVED_NOTICE.format(
        reason=SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE
    )

    def slow_invert(self):
        """Invert is being saved when the close gives up; the save will fail."""
        execute = self.rows.execute

        def held(_request, _operation):
            self.rows.execute = execute
            self.writer.entered.set()
            self.writer.gate.wait(_HELD_SAVE_SECONDS)
            raise self.writer.ending

        self.rows.execute = held
        self.writer.ending = RuntimeError("model failure")
        self.window.toggle_page_invert(True)
        self.assertTrue(self.saves.flush())
        self.writer.begin()
        self.give_up()

    def edit_again(self):
        self.window.toggle_page_invert(False)
        self.window.update_layer_visibility_deferred(_LAYERS[0], False)
        self.assertTrue(self.saves.flush())
        self.a.pump()
        self.assertEqual(self.rows.sent, [])

    def test_an_edit_of_the_setting_that_failed_is_sent_when_it_is_unchanged(self):
        self.slow_invert()
        self.edit_again()
        self.writer.let_go()
        self.settle()
        self.assertEqual(
            [list(sent) for sent in self.rows.sent],
            [[("page", _PAGE)], [("layer", _LAYERS[0])]],
        )
        self.assertEqual(self.stored("page", _PAGE, "invert"), (False,))
        self.assertEqual(self.shown(_PAGE, "invert"), (False,))
        self.assertEqual(self.stored("layer", _LAYERS[0], "show"), (False,))
        self.assertFalse(self.slow_save_line())
        self.assertIn(self.not_saved, self.ui.notices)
        self.assertEqual(self.boxes, [])

    def test_a_failed_slow_setting_shows_its_stored_value_again(self):
        self.slow_invert()
        self.assertEqual(self.shown(_PAGE, "invert"), (True,))
        self.writer.let_go()
        self.settle()
        self.assertEqual(self.shown(_PAGE, "invert"), (False,))
        self.assertEqual(
            self.ui.panel.unsaved_change_label.text(),
            self.not_saved,
        )
        self.assertEqual(self.boxes, [])

    def test_an_edit_of_the_setting_someone_else_changed_is_dropped_alone(self):
        self.slow_invert()
        self.edit_again()
        self.slip_in("page", _PAGE, invert=True)
        self.rows.before.pop()()
        self.writer.let_go()
        self.settle()
        self.assertEqual(
            [list(sent) for sent in self.rows.sent], [[("layer", _LAYERS[0])]]
        )
        self.assertEqual(self.stored("page", _PAGE, "invert"), (True,))
        self.assertEqual(self.shown(_PAGE, "invert"), (True,))
        self.assertEqual(self.stored("layer", _LAYERS[0], "show"), (False,))
        dropped = self.dropped_notice(PAGE_NAMED, self.shown(_PAGE, "name")[0])
        self.assertIn(dropped, self.notices())


_DROP_STEPS = ("drop", "long", "save", "edit", "remote", "wait", "expire")
_CLOSE_STEPS = (*_DROP_STEPS, "setting", "setting", "flush", "reload", "lock")


_CLOSE_ATTEMPTS = 12


def _random_steps(test, rng, steps=_DROP_STEPS):
    """Random drops (short, longer than the lease, during a save), the limit
    for kept writes running out, edits on both computers and waits; returns
    A's writes."""
    submitted = []
    for _step in range(rng.randrange(1, _HUNT_STEPS)):
        uid = rng.choice(test.takeoffs)
        action = rng.choice(steps)
        if action in {"setting", "flush", "lock"}:
            getattr(test.settings, action)()
        elif action == "expire":
            _rounds_with_a_short_limit(test, rng)
        elif action == "drop":
            test.drop()
        elif action == "long":
            test.drop(seconds=rng.uniform(5.0, _LEASE_OUTLASTING_SECONDS))
        elif action == "save":
            test.a.next_fault = "fail_after_lock"
            test.a.store.go_offline(rng.uniform(1.0, _LEASE_OUTLASTING_SECONDS))
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action in {"edit", "reload"}:
            if action == "reload":
                test.a.reconciliation.fail_next.append(("local", "refuse"))
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "remote":
            remote = test.edit(test.b, uid, rng.randrange(1000, 2000))
            test.rounds(lambda op=remote: bool(op.results), skip=(test.a,))
        else:
            test.rounds(count=rng.randrange(1, 4))
    return submitted


class _InvertedPage:
    """The delayed setting of the closing hunt: the page is inverted and back,
    and every loss is noted with whether the window was hidden at that moment."""

    def __init__(self, test):
        self.test = test
        self.wanted = None
        self.locked = False
        self.lost = 0
        self.lost_unseen = 0
        test.data.is_current_bid_locked = lambda: self.locked
        test.saves.save_failed.connect(self.failed)

    def setting(self):
        before = self.test.shown(_PAGE, "invert")[0]
        if not self.locked:
            self.test.window.toggle_page_invert(not before)
            self.test.saves._timer.stop()
        if self.test.shown(_PAGE, "invert")[0] != before:
            self.wanted = not before

    def flush(self):
        self.test.saves.flush()

    def lock(self):
        self.locked = not self.locked

    def failed(self, _result):
        calls = self.test.closing.calls
        self.wanted = None
        self.lost += 1
        self.lost_unseen += calls.count("hide") > calls.count("show")

    def broken(self, attempts, records):
        missing = self.wanted is not None and self.test.stored(
            "page", _PAGE, "invert"
        ) != (self.wanted,)
        if not missing and not self.lost_unseen:
            return []
        if attempts.anyway or attempts.told_of_a_loss:
            return [] if records else ["a setting was lost and nothing was logged"]
        return (
            []
            if attempts.closing.errors and not missing
            else ["a setting was lost and the close said nothing"]
        )


class _CloseAttempts:
    """Closes A, twice per attempt, and answers each question at random:
    wait, close anyway, or the connection comes back while it is asked."""

    def __init__(self, test, rng, submitted):
        self.test = test
        self.rng = rng
        self.submitted = submitted
        self.closing = test.closing
        self.asked = []
        self.anyway = False
        self.told_of_a_loss = False
        self.broken = []

    def reconnected(self):
        """The connection comes back, sometimes after the kept writes ran out
        of time (before, at or after the reconnect)."""

        def back():
            return not self.test.a.coordinator.databases_waiting_for_reconnect()

        if self.rng.choice((True, False)):
            return _rounds_with_a_short_limit(self.test, self.rng, back)
        return self.test.rounds(back)

    def answer(self):
        """Returns False when the answer keeps the app open."""
        closing = self.closing
        self.asked.append(self.named_count())
        answer = self.rng.choice(("wait", "anyway", "back"))
        if answer == "wait":
            closing.prompt().escapeButton().click()
            if closing.calls.count("hide") > closing.calls.count("show"):
                self.broken.append("waiting hid the window")
            self.reconnected()
            return False
        if answer == "anyway":
            self.anyway = True
            closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        else:
            self.reconnected()
            self.test.rounds(self.settled, count=40)
            if closing.prompt() is not None:
                self.answer_to_a_loss()
        return True

    def named_count(self):
        """The count the question names; without one it means all the writes."""
        text = self.closing.prompt().text()
        named = re.match(r"\d+", text)
        if named is None and "could not be saved" not in text:
            self.broken.append(f"the question names no count: {text}")
        return int(named[0]) if named else len(self.submitted)

    def settled(self):
        self.closing.guard.refresh()
        prompt = self.closing.prompt()
        return prompt is None or "could not be saved" in prompt.text()

    def answer_to_a_loss(self):
        closing = self.closing
        if not self.lost_a_write() and not self.test.settings.lost:
            self.broken.append("the question stayed after the reconnect")
        elif "could not be saved" not in closing.prompt().text():
            self.broken.append("the question hid that a write was lost")
        else:
            self.told_of_a_loss = True
        closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)

    def lost_a_write(self):
        return any(
            operation.results
            and self.test.outcome(operation) != MutationOutcomeStatus.COMMITTED
            for operation in self.submitted
        )

    def attempt(self):
        """Returns True once the attempt ended (closed or broken)."""
        closing = self.closing
        closing.close()
        closing.close()
        if closing.prompt() is not None and not self.answer():
            return False
        reported = len(closing.errors)
        closing.run_scheduled()
        self.test.rounds(
            lambda: (
                bool(closing.stops)
                or closing.prompt() is not None
                or len(closing.errors) > reported
            ),
            count=40,
        )
        if closing.stops:
            return True
        if closing.prompt() is None and len(closing.errors) == reported:
            self.broken.append("the close neither finished nor asked")
            return True
        return False


def _ran_out_of_time(operation):
    return operation.results[-1].message in {
        SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
        SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN,
    }


class _LogRecords(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def _losses_the_close_did_not_tell(closing, records, *, ran_out, unanswered):
    """Every write that ran out of time is in the count of a dialog or of the
    closing log; writes left without an answer are counted by the question's log
    and the closing log says that not everything was saved."""
    closing_lines = [
        record.getMessage()
        for record in records
        if record.name == main_window_module.logger.name
    ]
    counted = sum(
        int(count)
        for text in [message for _title, message in closing.errors] + closing_lines
        for count in re.findall(r"(\d+) changes? (?:was|were) not saved", text)
    )
    named = max(
        (
            record.args[0]
            for record in records
            if record.msg
            in {
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_THE_DATABASE_WAS_NOT,
            }
        ),
        default=0,
    )
    missing = []
    if counted < ran_out:
        missing.append(f"{ran_out} writes ran out of time, {counted} were told")
    if named < unanswered:
        missing.append(f"{unanswered} writes were left waiting, the log names {named}")
    if unanswered and not any(
        "not everything was saved" in line for line in closing_lines
    ):
        missing.append("writes were left and the closing log does not say so")
    return missing


def _hunt_close(test, seed):
    """Random drops and edits, then a close at a random moment answered at
    random. The close may report a write that was not saved (one being sent
    when the connection dropped is not re-sent; one whose item changed while
    it waited is dropped) with Shutdown Incomplete, and is then asked again;
    writes that waited for the connection longer than the limit must be
    counted in that box or in the log. Returns the broken invariants."""
    rng = NonCryptographicRandom(seed)
    submitted = _random_steps(test, rng, _CLOSE_STEPS)
    attempts = _CloseAttempts(test, rng, submitted)
    for _attempt in range(_CLOSE_ATTEMPTS):
        if attempts.attempt():
            break
    closing = test.closing
    broken = attempts.broken
    if not closing.stops:
        broken.append("the app never closed")
        return broken
    unanswered = [op for op in submitted if not op.results]
    if unanswered and not attempts.anyway:
        broken.append(f"{len(unanswered)} writes left without asking")
    if attempts.anyway and len(unanswered) > max(attempts.asked, default=0):
        broken.append("more writes were left than the question said")
    broken += [
        f"{operation.name} answered twice"
        for operation in submitted
        if _final_answers(operation) > 1
    ]
    broken += [f"overwrote: {item}" for item in test.model.database.overwrites]
    not_saved = [
        operation
        for operation in submitted
        if operation.results
        and test.outcome(operation) != MutationOutcomeStatus.COMMITTED
    ]
    if len(closing.errors) > len(not_saved) + test.settings.lost or any(
        title != MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE
        for title, _message in closing.errors
    ):
        broken.append(f"a dialog opened without an unsaved write: {closing.errors}")
    ran_out = [operation for operation in not_saved if _ran_out_of_time(operation)]
    told = attempts.anyway or attempts.told_of_a_loss or closing.errors
    if ran_out and not told:
        broken.append(
            f"{len(ran_out)} writes ran out of time and the close said nothing"
        )
    broken += _losses_the_close_did_not_tell(
        closing, test.logged.records, ran_out=len(ran_out), unanswered=len(unanswered)
    )
    broken += test.settings.broken(attempts, test.logged.records)
    if test.boxes or test.conflict_dialogs:
        broken.append("a dialog opened")
    return broken


class ClosingHuntTests(_SharedSettingsBase):
    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a, self.saves)
        self.settings = _InvertedPage(self)
        self.logged = _LogRecords()
        logger = logging.getLogger("ost_visualizer")
        logger.addHandler(self.logged)
        self.addCleanup(logger.removeHandler, self.logged)

    def test_seeded_close_hunt(self):
        for seed in range(CLOSE_HUNT_SEEDS):
            if seed:
                self.doCleanups()
                self.setUp()
            self.assertEqual(_hunt_close(self, seed), [], f"failing seed {seed}")


if __name__ == "__main__":
    unittest.main()
