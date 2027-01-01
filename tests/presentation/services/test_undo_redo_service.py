import unittest
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtWidgets

from ost_visualizer.application.dtos.active_bid_locked_error import (
    ActiveBidLockedError,
    locked_bid_refusal_result,
)
from ost_visualizer.application.dtos.collaboration_dtos import (
    LockHolder,
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.services.undo_redo_service import (
    AnnotationHistoryTarget,
    HistoryStepRefusedError,
    HistoryTargetUnavailableError,
    LocalChangeRefusedError,
    LocalHistoryAction,
    MutationHistoryState,
    TakeoffHistoryTarget,
    UndoRedoService,
    condition_history_changes,
    remote_content_history_changes,
)
from ost_visualizer.presentation.texts import (
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE,
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE_BECAUSE,
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE,
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE_BECAUSE,
    UNDO_REDO_SERVICE_TITLE_REDO,
    UNDO_REDO_SERVICE_TITLE_UNDO,
)
from ost_visualizer.presentation.utils.lock_refusal import (
    local_refusal_result,
    refused_local_save_result,
    report_lost_edit,
)
from ost_visualizer.shared.texts import (
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT,
)
from tests.helpers.raised import fail_with

_UNDO_MODULE = "ost_visualizer.presentation.services.undo_redo_service"


def _write_failed() -> RuntimeError:
    return RuntimeError("write failed")


def _submit_failed() -> RuntimeError:
    return RuntimeError("submit failed")


def _target_gone() -> HistoryTargetUnavailableError:
    return HistoryTargetUnavailableError("10")


class UndoRedoServiceTests(unittest.TestCase):
    def test_restore_rebinds_captured_lifetime_not_later_reused_uid(self):
        bid_ref = BidRef("database", "7")
        first = TakeoffHistoryTarget(bid_ref, "20", "10")
        other_page = TakeoffHistoryTarget(bid_ref, "21", "10")
        self.service.push_local(
            lambda: True, lambda: True, takeoff_targets=(first, other_page)
        )
        first_deleted = self.service.suspend_deleted_takeoffs(bid_ref, (first,))
        self.assertTrue(other_page.available)
        second = TakeoffHistoryTarget(bid_ref, "20", "10")
        self.service.push_local(lambda: True, lambda: True, takeoff_targets=(second,))
        second_deleted = self.service.suspend_deleted_takeoffs(bid_ref, (second,))
        self.assertEqual(len(second_deleted), 1)
        self.assertIs(second_deleted[0], second)
        self.service.rebind_restored_takeoffs(
            bid_ref, {("20", "10"): "50"}, second_deleted
        )
        self.assertFalse(first.available)
        self.assertEqual(first.uid, "10")
        self.service.rebind_restored_takeoffs(
            bid_ref, {("20", "10"): "60"}, first_deleted
        )
        self.assertEqual((first.uid, second.uid, other_page.uid), ("60", "50", "10"))
        self.assertTrue(first.available)
        self.assertTrue(second.available)
        self.assertTrue(other_page.available)

    def test_cleared_history_cannot_be_rebound_by_late_restore(self):
        bid_ref = BidRef("database", "7")
        target = TakeoffHistoryTarget(bid_ref, "20", "10")
        self.service.push_local(lambda: True, lambda: True, takeoff_targets=(target,))
        suspended = self.service.suspend_deleted_takeoffs(bid_ref, (target,))
        self.service.clear()
        self.service.rebind_restored_takeoffs(bid_ref, {("20", "10"): "50"}, suspended)
        self.assertFalse(target.available)
        self.assertEqual(target.uid, "10")

    def setUp(self):
        self.service = UndoRedoService()
        self.service.set_active_bid(BidRef("database", "7"))

    @staticmethod
    def _mutation_result(status: MutationOutcomeStatus) -> QueuedMutationResult:
        return QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=str(uuid.uuid4()),
            outcome_status=status,
            commit_attempted=status == MutationOutcomeStatus.COMMITTED,
        )

    def test_failed_synchronous_undo_does_not_advance_history(self):
        calls = []
        self.service.push_local(lambda: calls.append("undo") or False, lambda: True)
        self.service.undo()
        self.assertEqual(calls, ["undo"])
        self.assertTrue(self.service.can_undo())
        self.assertFalse(self.service.can_redo())
        self.service.undo()
        self.assertEqual(calls, ["undo", "undo"])

    def test_failed_synchronous_redo_keeps_entry_on_redo_stack(self):
        calls = []
        self.service.push_local(lambda: True, lambda: calls.append("redo") or False)
        self.service.undo()
        self.service.redo()
        self.assertEqual(calls, ["redo"])
        self.assertFalse(self.service.can_undo())
        self.assertTrue(self.service.can_redo())

    def test_exception_during_redo_leaves_entry_on_redo_stack(self):
        def fail():
            raise _write_failed()

        self.service.push_local(lambda: True, fail)
        self.service.undo()
        with self.assertLogs(self.service.logger, level="ERROR") as logs:
            self.service.redo()
        self.assertIn("Error during local history mutation", logs.output[0])
        self.assertFalse(self.service.can_undo())
        self.assertTrue(self.service.can_redo())

    def test_exception_during_undo_leaves_entry_on_undo_stack(self):
        def fail():
            raise _write_failed()

        self.service.push_local(fail, lambda: True)
        with self.assertLogs(self.service.logger, level="ERROR"):
            self.service.undo()
        self.assertTrue(self.service.can_undo())
        self.assertFalse(self.service.can_redo())

    def test_exception_while_submitting_async_history_releases_the_transition(self):
        def explode(_complete):
            raise _submit_failed()

        self.service.push(explode, lambda _complete: None)
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as dialog,
            self.assertLogs(self.service.logger, level="ERROR"),
        ):
            self.service.undo()
        dialog.assert_called_once()
        self.assertTrue(self.service.can_undo())
        self.assertFalse(self.service.can_redo())

    def test_async_history_waits_for_successful_completion(self):
        undo_completions = []
        redo_completions = []

        def append(complete):
            return undo_completions.append(complete)

        def append_2(complete):
            return redo_completions.append(complete)

        self.service.push(
            append,
            append_2,
        )
        self.service.undo()
        self.assertFalse(self.service.can_undo())
        self.assertFalse(self.service.can_redo())
        self.service.undo()
        self.service.redo()
        self.assertEqual(len(undo_completions), 1)
        self.assertEqual(redo_completions, [])
        undo_completions.pop()(self._mutation_result(MutationOutcomeStatus.REJECTED))
        self.assertTrue(self.service.can_undo())
        self.assertFalse(self.service.can_redo())
        self.service.undo()
        undo_completions.pop()(self._mutation_result(MutationOutcomeStatus.COMMITTED))
        self.assertFalse(self.service.can_undo())
        self.assertTrue(self.service.can_redo())
        self.service.redo()
        redo_completions.pop()(self._mutation_result(MutationOutcomeStatus.COMMITTED))
        self.assertTrue(self.service.can_undo())
        self.assertFalse(self.service.can_redo())

    def test_delayed_history_for_inactive_bid_is_rejected(self):
        originating_bid = BidRef("database", "7")
        self.service.set_active_bid(BidRef("database", "8"))
        changes = []
        self.service.set_change_callback(lambda: changes.append("changed"))
        self.service.push_for_bid(
            originating_bid,
            lambda _complete: None,
            lambda _complete: None,
        )
        self.assertFalse(self.service.can_undo())
        self.assertEqual(changes, [])
        self.service.set_active_bid(originating_bid)
        changes.clear()
        self.service.push_for_bid(
            originating_bid,
            lambda complete: complete(
                self._mutation_result(MutationOutcomeStatus.COMMITTED)
            ),
            lambda _complete: None,
        )
        self.assertEqual(changes, ["changed"])
        self.assertTrue(self.service.can_undo())

    def test_forward_mutation_blocks_older_undo_until_its_history_is_ready(self):
        calls = []
        self.service.push_local(
            lambda: calls.append("older-undo") or True,
            lambda: True,
        )
        bid_ref = BidRef("database", "7")
        token = self.service.begin_forward_mutation(bid_ref)
        self.assertFalse(self.service.can_undo())
        self.service.undo()
        self.assertEqual(calls, [])
        self.service.push_local(
            lambda: calls.append("newer-undo") or True,
            lambda: True,
        )
        self.assertFalse(self.service.can_undo())
        self.service.finish_forward_mutation(token)
        self.assertTrue(self.service.can_undo())
        self.service.undo()
        self.assertEqual(calls, ["newer-undo"])

    def test_clearing_history_invalidates_forward_mutation_token(self):
        bid_ref = BidRef("database", "7")
        token = self.service.begin_forward_mutation(bid_ref)
        self.assertTrue(self.service.is_forward_mutation_current(token))
        self.service.clear()
        self.assertFalse(self.service.is_forward_mutation_current(token))
        self.service.push_local(lambda: True, lambda: True)
        self.assertTrue(self.service.can_undo())
        self.service.bind_latest_history_to_forward_mutation(token)
        self.service.finish_forward_mutation(token)
        self.assertTrue(self.service.can_undo())

    def test_a_finished_or_missing_token_is_not_current_and_binds_nothing(self):
        self.service.push_local(lambda: True, lambda: True)
        finished = self.service.begin_forward_mutation(BidRef("database", "7"))
        self.service.finish_forward_mutation(finished)
        for token in (finished, None):
            with self.subTest(token=token):
                self.assertIs(self.service.is_forward_mutation_current(token), False)
                self.service.bind_latest_history_to_forward_mutation(token)
                self.service.finish_forward_mutation(token)
                self.assertIsNone(self.service._undo_stack[0].forward_sequence)

    def test_a_newer_step_stays_on_top_when_an_older_undo_is_answered(self):
        sent = []
        self.service.push(sent.append, self.fail, label="older")
        self.service.undo()
        self.service.push_local(lambda: True, lambda: True, label="newer")
        sent[0](self._mutation_result(MutationOutcomeStatus.COMMITTED))
        self.assertEqual(self.service.undo_label(), "newer")
        self.assertNotIn("newer", [entry.label for entry in self.service._redo_stack])

    def test_forward_mutation_for_inactive_bid_is_not_tracked(self):
        self.assertIsNone(self.service.begin_forward_mutation(BidRef("database", "8")))
        self.service.push_local(lambda: True, lambda: True)
        self.assertTrue(self.service.can_undo())

    def test_out_of_order_forward_completions_keep_submission_history_order(self):
        bid_ref = BidRef("database", "7")
        first = self.service.begin_forward_mutation(bid_ref)
        second = self.service.begin_forward_mutation(bid_ref)
        calls = []
        self.service.push_local(
            lambda: calls.append("second") or True,
            lambda: True,
        )
        self.service.bind_latest_history_to_forward_mutation(second)
        self.service.finish_forward_mutation(second)
        self.assertFalse(self.service.can_undo())
        self.service.push_local(
            lambda: calls.append("first") or True,
            lambda: True,
        )
        self.service.bind_latest_history_to_forward_mutation(first)
        self.service.finish_forward_mutation(first)
        self.service.undo()
        self.assertEqual(calls, ["second"])
        self.service.undo()
        self.assertEqual(calls, ["second", "first"])

    def test_forward_ordering_does_not_reorder_completed_local_history(self):
        calls = []
        bid_ref = BidRef("database", "7")
        first = self.service.begin_forward_mutation(bid_ref)
        self.service.push_local(lambda: calls.append("first") or True, lambda: True)
        self.service.bind_latest_history_to_forward_mutation(first)
        self.service.finish_forward_mutation(first)
        self.service.push_local(lambda: calls.append("local") or True, lambda: True)
        last = self.service.begin_forward_mutation(bid_ref)
        self.service.push_local(lambda: calls.append("last") or True, lambda: True)
        self.service.bind_latest_history_to_forward_mutation(last)
        self.service.finish_forward_mutation(last)
        for _expected in ("last", "local", "first"):
            self.service.undo()
        self.assertEqual(calls, ["last", "local", "first"])

    def test_uncertain_async_history_stays_frozen_until_recovery(self):
        completions = []

        def append(complete):
            return completions.append(complete)

        self.service.push(
            append,
            lambda _complete: None,
        )
        self.service.undo()
        complete = completions.pop()
        complete(
            QueuedMutationResult(
                database_id="database",
                runtime_generation=1,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            )
        )
        self.assertFalse(self.service.can_undo())
        self.assertFalse(self.service.can_redo())
        self.service.undo()
        self.service.redo()
        self.assertEqual(completions, [])
        complete(
            QueuedMutationResult(
                database_id="database",
                runtime_generation=1,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.COMMITTED,
                commit_attempted=True,
            )
        )
        self.assertFalse(self.service.can_undo())
        self.assertTrue(self.service.can_redo())

    def test_late_cleared_history_callback_cannot_thaw_new_uncertain_history(self):
        stale_completions = []
        current_completions = []

        def append(complete):
            return stale_completions.append(complete)

        self.service.push(
            append,
            lambda _complete: None,
        )
        self.service.undo()
        self.service.clear()

        def append_2(complete):
            return current_completions.append(complete)

        self.service.push(
            append_2,
            lambda _complete: None,
        )
        self.service.undo()
        current_complete = current_completions.pop()
        current_complete(
            self._mutation_result(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN)
        )
        self.service.push(
            lambda _complete: None,
            lambda _complete: None,
        )
        stale_completions.pop()(self._mutation_result(MutationOutcomeStatus.REJECTED))
        self.assertFalse(self.service.can_undo())
        current_complete(self._mutation_result(MutationOutcomeStatus.COMMITTED))
        self.assertTrue(self.service.can_undo())

    def test_typed_mixed_move_has_no_drift_after_one_hundred_cycles(self):
        selected = {
            ("takeoff", "10"),
            ("line", "10"),
            ("arrow", "10"),
            ("text", "10"),
        }
        unrelated = ("takeoff", "99")
        before = dict.fromkeys(selected, (0.0, 0.0))
        before[unrelated] = (99.0, 99.0)
        after = dict(before)
        for identity in selected:
            after[identity] = (10.0, 20.0)
        state = dict(after)

        def restore(snapshot):
            for identity in selected:
                state[identity] = snapshot[identity]
            return True

        self.service.push_local(
            lambda: restore(before),
            lambda: restore(after),
        )
        for _cycle in range(100):
            self.service.undo()
            self.assertEqual(state, before)
            self.service.redo()
            self.assertEqual(state, after)
        self.assertEqual(state[unrelated], (99.0, 99.0))

    def test_main_and_detached_histories_are_isolated(self):
        detached = UndoRedoService()
        detached.set_active_bid(BidRef("database", "7"))
        calls = []
        self.service.push_local(
            lambda: calls.append("main") or True,
            lambda: True,
        )
        detached.push_local(
            lambda: calls.append("detached") or True,
            lambda: True,
        )
        self.service.undo()
        self.assertEqual(calls, ["main"])
        self.assertTrue(detached.can_undo())
        detached.undo()
        self.assertEqual(calls, ["main", "detached"])
        self.assertTrue(self.service.can_redo())
        self.assertTrue(detached.can_redo())
        self.assertFalse(self.service.can_undo())
        self.assertFalse(detached.can_undo())

    def test_write_guard_blocks_undo_and_redo_without_running_actions(self):
        calls = []
        allowed = [False]
        self.service.set_write_guard(lambda: allowed[0])
        self.service.push_local(
            lambda: calls.append("undo") or True,
            lambda: calls.append("redo") or True,
        )
        self.service.undo()
        self.assertEqual(calls, [])
        self.assertTrue(self.service.can_undo())
        allowed[0] = True
        self.service.undo()
        allowed[0] = False
        self.service.redo()
        self.assertEqual(calls, ["undo"])
        self.assertTrue(self.service.can_redo())

    def test_new_push_discards_redo_stack(self):
        self.service.push_local(lambda: True, lambda: True)
        self.service.undo()
        self.assertTrue(self.service.can_redo())
        self.service.push_local(lambda: True, lambda: True)
        self.assertFalse(self.service.can_redo())
        self.assertTrue(self.service.can_undo())

    def test_history_is_bounded_and_drops_oldest_entries(self):
        service = UndoRedoService(max_size=2)
        service.set_active_bid(BidRef("database", "7"))
        calls = []
        for name in ("one", "two", "three"):
            service.push_local(
                lambda name=name: calls.append(name) or True, lambda: True
            )
        for _attempt in range(3):
            service.undo()
        self.assertEqual(calls, ["three", "two"])
        self.assertFalse(service.can_undo())

    def test_push_without_active_bid_is_ignored(self):
        service = UndoRedoService()
        service.push_local(lambda: True, lambda: True)
        self.assertFalse(service.can_undo())
        service.set_active_bid(BidRef("database", "7"))
        self.assertFalse(service.can_undo())

    def test_switching_active_bid_clears_history_and_invalidates_targets(self):
        target = TakeoffHistoryTarget(BidRef("database", "7"), "20", "10")
        self.service.push_local(lambda: True, lambda: True, takeoff_targets=(target,))
        self.service.set_active_bid(BidRef("database", "7"))
        self.assertTrue(self.service.can_undo())
        self.assertTrue(target.available)
        self.service.set_active_bid(BidRef("database", "8"))
        self.assertFalse(self.service.can_undo())
        self.assertFalse(target.available)

    def test_a_conflicting_history_operation_drops_the_entry(self):
        self.service.push(
            lambda complete: complete(
                QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id=str(uuid.uuid4()),
                    outcome_status=MutationOutcomeStatus.CONFLICT,
                )
            ),
            lambda _complete: None,
        )
        self.service.undo()
        self.assertFalse(self.service.can_undo())
        self.assertFalse(self.service.can_redo())


class UndoRedoServiceWaitingEditTests(unittest.TestCase):
    """UndoRedoService.set_before_transition."""

    def setUp(self):
        self.bid_ref = BidRef("database", "7")
        self.service = UndoRedoService()
        self.service.set_active_bid(self.bid_ref)
        self.calls = []

    def _push(self, name):
        self.service.push_local(
            lambda: self.calls.append(f"undo {name}") or True,
            lambda: self.calls.append(f"redo {name}") or True,
            label=name,
        )

    def _labels(self):
        return (
            [entry.label for entry in self.service._undo_stack],
            [entry.label for entry in self.service._redo_stack],
        )

    def _settle_as_newer_edit(self, bid_ref):
        self.calls.append(bid_ref)
        self.service.set_before_transition(None)
        self._push("waiting")
        return True

    def test_an_edit_that_settles_first_is_the_one_that_is_undone(self):
        self._push("older")
        self.service.set_before_transition(self._settle_as_newer_edit)
        self.assertIs(self.service.undo(), True)
        self.assertEqual(self.calls, [self.bid_ref, "undo waiting"])
        self.assertEqual(self._labels(), (["older"], ["waiting"]))

    def test_an_edit_that_settles_before_a_redo_replaces_the_redo_history(self):
        self._push("older")
        self.service.undo()
        self.service.set_before_transition(self._settle_as_newer_edit)
        self.assertIs(self.service.redo(), False)
        self.assertEqual(self.calls, ["undo older", self.bid_ref])
        self.assertEqual(self._labels(), (["waiting"], []))

    def test_nothing_is_undone_or_redone_while_an_edit_still_waits(self):
        self._push("older")
        self._push("undone")
        self.service.undo()
        self.calls.clear()
        self.service.set_before_transition(lambda _bid_ref: False)
        self.assertIs(self.service.undo(), False)
        self.assertIs(self.service.redo(), False)
        self.assertEqual(self.calls, [])
        self.assertEqual(self._labels(), (["older"], ["undone"]))

    def test_an_edit_sent_by_the_settling_blocks_the_transition(self):
        def send(bid_ref):
            self.service.begin_forward_mutation(bid_ref)
            return True

        self._push("older")
        self.service.set_before_transition(send)
        self.assertIs(self.service.undo(), False)
        self.assertEqual(self.calls, [])

    def test_undo_and_redo_are_not_offered_while_an_edit_waits_for_its_answer(self):
        self._push("older")
        self._push("undone")
        self.service.undo()
        self.assertIs(self.service.can_undo(), True)
        self.assertIs(self.service.can_redo(), True)
        token = self.service.begin_forward_mutation(self.bid_ref)
        self.assertIs(self.service.can_undo(), False)
        self.assertIs(self.service.can_redo(), False)
        self.service.finish_forward_mutation(token)
        self.assertIs(self.service.can_undo(), True)
        self.assertIs(self.service.can_redo(), True)

    def test_waiting_edits_stay_untouched_when_the_transition_cannot_start(self):
        pending = []
        self.service.push(pending.append, self.fail)
        self.service.undo()
        self.service.set_before_transition(self.fail)
        self.assertIs(self.service.undo(), False)
        self.assertIs(self.service.redo(), False)
        self.assertEqual(len(pending), 1)
        self.service.clear()
        self._push("older")
        self.service.set_write_guard(lambda: False)
        self.assertIs(self.service.undo(), False)


class UndoRedoServiceButtonTests(unittest.TestCase):
    """What UndoRedoService reports to the Undo and Redo buttons."""

    def setUp(self):
        self.bid_ref = BidRef("database", "7")
        self.service = UndoRedoService()
        self.service.set_active_bid(self.bid_ref)
        self.reported = []

    def _push(self):
        self.service.push_local(lambda: True, lambda: True)

    def _watch(self):
        self.reported.clear()
        self.service.set_change_callback(
            lambda: self.reported.append(
                (self.service.can_undo(), self.service.can_redo())
            )
        )

    def test_the_buttons_follow_an_edit_that_waits_and_is_refused(self):
        self._push()
        self._watch()
        token = self.service.begin_forward_mutation(self.bid_ref)
        self.assertEqual(self.reported, [(False, False)])
        self.service.finish_forward_mutation(token)
        self.assertEqual(self.reported, [(False, False), (True, False)])

    def test_the_buttons_follow_an_undo_that_waits_or_cannot_be_sent(self):
        self.service.push(lambda _done: None, self.fail)
        self._watch()
        self.service.undo()
        self.assertEqual(self.reported, [(False, False)])
        self.service.clear()

        def refuse(_done):
            raise _submit_failed()

        self.service.push(refuse, self.fail)
        self._watch()
        self.service.undo(user_initiated=False)
        self.assertEqual(self.reported, [(False, False), (True, False)])

    def test_the_buttons_are_told_when_they_wait_for_a_save(self):
        def waits():
            return (
                self.service.undo_waits_for_save(),
                self.service.redo_waits_for_save(),
            )

        self.assertEqual(waits(), (False, False))
        token = self.service.begin_forward_mutation(self.bid_ref)
        self.assertEqual(waits(), (True, False))
        self.service.finish_forward_mutation(token)
        self.assertEqual(waits(), (False, False))
        self._push()
        self._push()
        self.service.undo()
        self.assertEqual(waits(), (False, False))
        token = self.service.begin_forward_mutation(self.bid_ref)
        self.assertEqual(waits(), (True, True))
        self.service.finish_forward_mutation(token)
        self.service.push(lambda _done: None, self.fail)
        self.service.undo()
        self.assertEqual(waits(), (True, False))

    def test_clearing_any_kind_of_history_empties_it_and_tells_the_buttons_once(self):
        def undone():
            self._push()
            self.service.undo()

        kinds = {
            "undo": self._push,
            "redo": undone,
            "waiting": lambda: self.service.begin_forward_mutation(self.bid_ref),
        }
        for name, record in kinds.items():
            with self.subTest(name):
                record()
                self._watch()
                self.service.clear()
                self.assertEqual(self.reported, [(False, False)])
                self.assertEqual(self.service._undo_stack, [])
                self.assertEqual(self.service._redo_stack, [])
                self.service.clear()
                self.assertEqual(self.reported, [(False, False)])
                self.service.set_change_callback(None)


class UndoRedoServiceLabelTests(unittest.TestCase):
    def setUp(self):
        self.service = UndoRedoService()
        self.service.set_active_bid(BidRef("database", "7"))

    def test_entries_carry_an_optional_label_for_the_top_of_the_stack(self):
        self.assertEqual(self.service.undo_label(), "")
        self.service.push_local(lambda: True, lambda: True)
        self.assertEqual(self.service.undo_label(), "")
        self.service.push_local(lambda: True, lambda: False, label="AI: 1 slab")
        self.assertEqual(self.service.undo_label(), "AI: 1 slab")
        self.service.push_for_bid(
            BidRef("database", "7"),
            lambda complete: None,
            lambda complete: None,
            label="AI: scale",
        )
        self.assertEqual(self.service.undo_label(), "AI: scale")
        self.service.push(lambda complete: None, lambda complete: None)
        self.assertEqual(self.service.undo_label(), "")

    def test_a_ready_entry_can_be_discarded_from_anywhere_in_history(self):
        bid_ref = BidRef("database", "7")
        undone = []
        older = self.service.push_for_bid(
            bid_ref, lambda complete: undone.append("older"), lambda complete: None
        )
        discarded = self.service.push_for_bid(
            bid_ref, lambda complete: undone.append("discarded"), lambda complete: None
        )
        newer = self.service.push_for_bid(
            bid_ref, lambda complete: undone.append("newer"), lambda complete: None
        )
        self.assertIsNotNone(older)
        self.assertIsNone(
            self.service.push_for_bid(
                BidRef("database", "8"), lambda complete: None, lambda complete: None
            )
        )
        self.assertTrue(self.service.discard_entry(discarded))
        self.assertFalse(self.service.discard_entry(discarded))
        self.assertEqual(self.service._undo_stack, [older, newer])
        newer.state = MutationHistoryState.UNDO_PENDING
        self.assertFalse(self.service.discard_entry(newer))
        self.assertEqual(self.service._undo_stack, [older, newer])

    def test_discarding_notifies_only_when_an_entry_was_removed(self):
        changes = []
        bid_ref = BidRef("database", "7")
        entry = self.service.push_for_bid(
            bid_ref, lambda complete: None, lambda complete: None
        )
        self.service.set_change_callback(lambda: changes.append("changed"))
        self.assertIs(self.service.discard_entry(entry), True)
        self.assertEqual(changes, ["changed"])
        self.assertIs(self.service.discard_entry(entry), False)
        self.assertEqual(changes, ["changed"])

    def test_an_entry_on_the_redo_stack_can_be_discarded(self):
        bid_ref = BidRef("database", "7")
        entry = self.service.push_for_bid(
            bid_ref,
            lambda complete: complete(
                QueuedMutationResult(
                    database_id="database",
                    runtime_generation=0,
                    operation_id=str(uuid.uuid4()),
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                )
            ),
            lambda complete: None,
        )
        self.service.undo()
        self.assertTrue(self.service.can_redo())
        self.assertIs(self.service.discard_entry(entry), True)
        self.assertEqual(self.service._redo_stack, [])
        self.assertFalse(self.service.can_redo())
        self.assertFalse(self.service.can_undo())

    def test_pending_and_uncertain_entries_are_never_discarded(self):
        bid_ref = BidRef("database", "7")
        for state in (
            MutationHistoryState.UNDO_PENDING,
            MutationHistoryState.REDO_PENDING,
            MutationHistoryState.UNCERTAIN,
        ):
            with self.subTest(state=state):
                changes = []
                entry = self.service.push_for_bid(
                    bid_ref, lambda complete: None, lambda complete: None
                )
                self.service.set_change_callback(
                    lambda *, changes=changes: changes.append("changed")
                )
                entry.state = state
                self.assertIs(self.service.discard_entry(entry), False)
                self.assertIs(self.service._undo_stack[-1], entry)
                self.assertEqual(changes, [])
                self.service.set_change_callback(None)

    def test_an_uncertain_undo_keeps_its_entry_until_recovery(self):
        bid_ref = BidRef("database", "7")
        completions = []
        entry = self.service.push_for_bid(
            bid_ref, completions.append, lambda complete: None
        )
        self.service.undo()
        completions[0](
            QueuedMutationResult(
                database_id="database",
                runtime_generation=0,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            )
        )
        self.assertEqual(entry.state, MutationHistoryState.UNCERTAIN)
        self.assertIs(self.service.discard_entry(entry), False)
        self.assertEqual(self.service._undo_stack, [entry])


class MdbSqlBehaviorParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def _result(status: MutationOutcomeStatus) -> QueuedMutationResult:
        return QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=str(uuid.uuid4()),
            outcome_status=status,
            commit_attempted=status == MutationOutcomeStatus.COMMITTED,
        )

    def test_failed_history_operation_stays_undoable_for_mdb_and_sql(self):
        for backend in ("mdb", "sql"):
            with self.subTest(backend=backend):
                history = UndoRedoService()
                history.set_active_bid(BidRef("database", "7"))
                if backend == "mdb":
                    history.push_local(lambda: False, lambda: True)
                else:
                    history.push(
                        lambda complete: complete(
                            self._result(MutationOutcomeStatus.REJECTED)
                        ),
                        lambda complete: complete(
                            self._result(MutationOutcomeStatus.COMMITTED)
                        ),
                    )
                history.undo()
                self.assertTrue(history.can_undo())
                self.assertFalse(history.can_redo())

    def test_committed_history_operation_advances_for_mdb_and_sql(self):
        for backend in ("mdb", "sql"):
            with self.subTest(backend=backend):
                history = UndoRedoService()
                history.set_active_bid(BidRef("database", "7"))
                if backend == "mdb":
                    history.push_local(lambda: True, lambda: True)
                else:
                    history.push(
                        lambda complete: complete(
                            self._result(MutationOutcomeStatus.COMMITTED)
                        ),
                        lambda complete: complete(
                            self._result(MutationOutcomeStatus.COMMITTED)
                        ),
                    )
                history.undo()
                self.assertFalse(history.can_undo())
                self.assertTrue(history.can_redo())


class DeletedItemHistoryTests(unittest.TestCase):
    """A deleted item is suspended in every step that names it."""

    BID = BidRef("database", "7")

    def _takeoff(self, uid):
        return TakeoffHistoryTarget(self.BID, "20", uid)

    def _annotation(self, uid):
        return AnnotationHistoryTarget(self.BID, "20", "rect", uid)

    def test_deleting_and_restoring_an_item_reaches_every_step(self):
        kinds = (
            ("takeoff", self._takeoff, ("20", "10")),
            ("annotation", self._annotation, ("20", "rect", "10")),
        )
        for kind, target, identity in kinds:
            with self.subTest(kind):
                service = UndoRedoService()
                service.set_active_bid(self.BID)
                suspend = getattr(service, f"suspend_deleted_{kind}s")
                restore = getattr(service, f"rebind_restored_{kind}s")
                first, second, other = (target(uid) for uid in ("10", "10", "11"))
                for step in (first, other, second):
                    service.push_local(
                        lambda: True, lambda: True, **{f"{kind}_targets": (step,)}
                    )
                service.undo()
                deleted = target("10")
                suspended = suspend(self.BID, (deleted,))
                self.assertEqual(
                    {id(item) for item in suspended},
                    {id(item) for item in (deleted, first, second)},
                )
                self.assertEqual(
                    [item.available for item in (first, second, other)],
                    [False, False, True],
                )
                restore(self.BID, {identity: "50"}, suspended)
                self.assertEqual(
                    [(item.uid, item.available) for item in (first, second, other)],
                    [("50", True), ("50", True), ("11", True)],
                )
                gone = target("11")
                gone.available = False
                self.assertEqual(suspend(self.BID, (gone,)), ())
                self.assertIs(other.available, True)


class AnnotationDeletionScopeTests(unittest.TestCase):
    def test_deletion_invalidation_requires_database_bid_page_and_type(self):

        bid = BidRef("one.mdb", "7")
        history = UndoRedoService()
        history.set_active_bid(bid)
        text = AnnotationHistoryTarget(bid, "p1", "text", "1")
        rect = AnnotationHistoryTarget(bid, "p1", "rect", "1")
        other_page = AnnotationHistoryTarget(bid, "p2", "text", "1")
        history.push_local(
            lambda: True, lambda: True, annotation_targets=(text, rect, other_page)
        )
        for database, bid_uid in (("two.mdb", "7"), ("one.mdb", "8")):
            history.invalidate_deleted_annotation_lifetimes(
                database, bid_uid, (("p1", "text", "1"),), "peer"
            )
            self.assertTrue(text.available)
        history.invalidate_deleted_annotation_lifetimes(
            "one.mdb", "7", (("p1", "text", "1"),), "peer"
        )
        self.assertFalse(text.available)
        self.assertTrue(rect.available)
        self.assertTrue(other_page.available)

    def test_own_history_owner_does_not_invalidate_its_own_targets(self):

        bid = BidRef("one.mdb", "7")
        history = UndoRedoService()
        history.set_active_bid(bid)
        text = AnnotationHistoryTarget(bid, "p1", "text", "1")
        history.push_local(lambda: True, lambda: True, annotation_targets=(text,))
        history.invalidate_deleted_annotation_lifetimes(
            "one.mdb", "7", (("p1", "text", "1"),), history._annotation_history_owner
        )
        self.assertTrue(text.available)

    def test_suspended_deletion_publishes_scoped_event_and_restore_rebinds_targets(
        self,
    ):

        bid = BidRef("one.mdb", "7")
        events = EventBus()
        published = []
        events.subscribe(
            AppEvents.ANNOTATION_LIFETIMES_DELETED,
            lambda **payload: published.append(payload),
        )
        history = UndoRedoService(event_bus=events)
        history.set_active_bid(bid)
        text = AnnotationHistoryTarget(bid, "p1", "text", "1")
        rect = AnnotationHistoryTarget(bid, "p1", "rect", "1")
        history.push_local(lambda: True, lambda: True, annotation_targets=(text, rect))
        suspended = history.suspend_deleted_annotations(bid, (text,))
        self.assertEqual(suspended, (text,))
        self.assertFalse(text.available)
        self.assertTrue(rect.available)
        self.assertEqual(
            published,
            [
                {
                    "database_id": "one.mdb",
                    "bid_uid": "7",
                    "identities": (("p1", "text", "1"),),
                    "history_owner": history._annotation_history_owner,
                }
            ],
        )
        history.rebind_restored_annotations(bid, {("p1", "text", "1"): "55"}, suspended)
        self.assertEqual((text.uid, text.available), ("55", True))
        self.assertEqual((rect.uid, rect.available), ("1", True))

    def test_deletion_for_inactive_bid_notifies_peers_but_suspends_nothing(self):

        events = EventBus()
        published = []
        events.subscribe(
            AppEvents.ANNOTATION_LIFETIMES_DELETED,
            lambda **payload: published.append(payload),
        )
        history = UndoRedoService(event_bus=events)
        history.set_active_bid(BidRef("one.mdb", "7"))
        other = BidRef("one.mdb", "8")
        target = AnnotationHistoryTarget(other, "p1", "text", "1")
        self.assertEqual(history.suspend_deleted_annotations(other, (target,)), ())
        self.assertTrue(target.available)
        self.assertEqual(
            [(payload["bid_uid"], payload["identities"]) for payload in published],
            [("8", (("p1", "text", "1"),))],
        )

    def test_cleared_history_cannot_be_rebound_by_late_annotation_restore(self):

        bid = BidRef("one.mdb", "7")
        history = UndoRedoService()
        history.set_active_bid(bid)
        text = AnnotationHistoryTarget(bid, "p1", "text", "1")
        history.push_local(lambda: True, lambda: True, annotation_targets=(text,))
        suspended = history.suspend_deleted_annotations(bid, (text,))
        history.clear()
        history.rebind_restored_annotations(bid, {("p1", "text", "1"): "55"}, suspended)
        self.assertEqual((text.uid, text.available), ("1", False))


class UndoRedoServiceStaleCompletionTests(unittest.TestCase):
    """A duplicate terminal delivery of an earlier history transition must not
    release the in-flight guard of a newer transition."""

    @staticmethod
    def _result(status):
        return QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=str(uuid.uuid4()),
            outcome_status=status,
        )

    def test_duplicate_terminal_of_a_finished_transition_does_not_unblock_the_next(
        self,
    ):
        history = UndoRedoService()
        history.set_active_bid(BidRef("database", "7"))
        submitted = []
        for label in ("first", "second"):
            history.push(
                lambda complete, label=label: submitted.append(
                    (label, "undo", complete)
                ),
                lambda complete, label=label: submitted.append(
                    (label, "redo", complete)
                ),
            )
        history.undo()
        label, kind, complete_second_undo = submitted[-1]
        self.assertEqual((label, kind), ("second", "undo"))
        complete_second_undo(self._result(MutationOutcomeStatus.COMMITTED))
        # The next transition (undo of the first entry) is now in flight.
        history.undo()
        self.assertEqual(
            [item[:2] for item in submitted], [("second", "undo"), ("first", "undo")]
        )
        # A duplicate terminal delivery of the second entry's undo arrives late.
        complete_second_undo(self._result(MutationOutcomeStatus.REJECTED))
        # The first entry's undo is still in flight: nothing else may start.
        history.redo()
        self.assertEqual(len(submitted), 2)
        self.assertFalse(history.can_redo())
        self.assertFalse(history.can_undo())
        # Its own completion releases the guard exactly once.
        submitted[1][2](self._result(MutationOutcomeStatus.COMMITTED))
        history.redo()
        self.assertEqual([item[:2] for item in submitted][-1], ("first", "redo"))


class UndoRedoServiceLockedBidRefusalTests(unittest.TestCase):
    """Decision P2: a history replay whose queued write is refused with
    ActiveBidLockedError (the Bid was locked after the entry was recorded) is a silent
    refusal: one warning (not the error log of an unexpected failure), no exception,
    the in-flight guard is released, the entry stays on its stack in the READY state and
    can be replayed once the Bid is unlocked."""

    def setUp(self):
        self.history = UndoRedoService()
        self.history.set_active_bid(BidRef("database", "7"))
        self.locked = True
        self.submitted = []
        self.changes = 0
        self.history.set_change_callback(self._changed)

    def _changed(self):
        self.changes += 1

    def _submit(self, label):
        def submit(complete):
            if self.locked:
                raise ActiveBidLockedError
            self.submitted.append((label, complete))

        return submit

    @staticmethod
    def _committed():
        return QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=str(uuid.uuid4()),
            outcome_status=MutationOutcomeStatus.COMMITTED,
        )

    def test_a_refused_undo_replay_is_silent_and_replayable(self):
        self.history.push(self._submit("undo"), self._submit("redo"))
        changes_before = self.changes
        with self.assertLogs(self.history.logger, "WARNING") as logged:
            self.history.undo()
        self.assertEqual(
            [(record.levelname, record.getMessage()) for record in logged.records],
            [("WARNING", "History mutation blocked: the active bid is locked")],
        )
        self.assertIsNone(logged.records[0].exc_info)
        # One notification when the replay started, one when it was refused.
        self.assertEqual(self.changes - changes_before, 2)
        self.assertTrue(self.history.can_undo())
        self.assertFalse(self.history.can_redo())
        self.assertEqual(self.submitted, [])
        self.locked = False
        self.history.undo()
        self.assertEqual([label for label, _complete in self.submitted], ["undo"])
        self.submitted[0][1](self._committed())
        self.assertTrue(self.history.can_redo())
        self.assertFalse(self.history.can_undo())

    def test_a_refused_redo_replay_is_silent_and_replayable(self):
        self.locked = False
        self.history.push(self._submit("undo"), self._submit("redo"))
        self.history.undo()
        self.submitted[0][1](self._committed())
        self.assertTrue(self.history.can_redo())
        self.locked = True
        with self.assertLogs(self.history.logger, "WARNING") as logged:
            self.history.redo()
        self.assertEqual(
            [record.getMessage() for record in logged.records],
            ["History mutation blocked: the active bid is locked"],
        )
        self.assertTrue(self.history.can_redo())
        self.assertFalse(self.history.can_undo())
        self.locked = False
        self.history.redo()
        self.assertEqual(
            [label for label, _complete in self.submitted], ["undo", "redo"]
        )

    def test_a_user_undo_or_redo_that_cannot_be_submitted_shows_an_error(self):
        # Scope pin: only the lock refusal is silent; any other submit failure of a
        # user's undo or redo opens the error dialog, logged with its traceback.
        failure = RuntimeError("submit failed")
        parent = object()

        def failing(_complete):
            raise failure

        def committed(complete):
            complete(
                QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id=str(uuid.uuid4()),
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                    commit_attempted=True,
                )
            )

        self.history.set_dialog_parent(parent)
        self.history.push(failing, failing)
        with patch(f"{_UNDO_MODULE}.show_error") as dialog:
            self.assertIs(self.history.undo(), False)
        dialog.assert_called_once_with(
            parent,
            UNDO_REDO_SERVICE_TITLE_UNDO,
            UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE,
            failure,
            context="Error while submitting history mutation",
            logger=self.history.logger,
        )
        self.assertTrue(self.history.can_undo())
        redo_history = UndoRedoService()
        redo_history.set_active_bid(BidRef("database", "7"))
        redo_history.set_dialog_parent(parent)
        redo_history.push(committed, failing)
        redo_history.undo()
        with patch(f"{_UNDO_MODULE}.show_error") as dialog:
            self.assertIs(redo_history.redo(), False)
        dialog.assert_called_once_with(
            parent,
            UNDO_REDO_SERVICE_TITLE_REDO,
            UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE,
            failure,
            context="Error while submitting history mutation",
            logger=redo_history.logger,
        )
        self.assertTrue(redo_history.can_redo())

    def test_a_step_whose_target_is_gone_names_the_reason(self):
        reasons = {
            "undo": UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE_BECAUSE,
            "redo": UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE_BECAUSE,
        }

        def gone():
            raise _target_gone()

        for name, reason in reasons.items():
            with self.subTest(name):
                service = UndoRedoService()
                service.set_active_bid(BidRef("database", "7"))
                actions = {"undo": lambda: True, "redo": lambda: True, name: gone}
                service.push_local(actions["undo"], actions["redo"])
                if name == "redo":
                    service.undo()
                with patch(f"{_UNDO_MODULE}.show_error") as shown:
                    self.assertIs(getattr(service, name)(), False)
                self.assertEqual(shown.call_args.args[2], reason)

    def test_a_redo_that_can_no_longer_be_done_leaves_the_list_after_its_message(self):
        def gone(*_done):
            raise _target_gone()

        def refused(*_done):
            fail_with(HistoryStepRefusedError("The view is gone."))

        def committed(complete):
            complete(_history_result(MutationOutcomeStatus.COMMITTED))

        for local in (False, True):
            for step, boxes in ((gone, 1), (refused, 0)):
                with self.subTest(local=local, step=step.__name__):
                    service = UndoRedoService()
                    service.set_active_bid(BidRef("database", "7"))
                    push = service.push_local if local else service.push
                    done = (lambda: True) if local else committed
                    push(done, done, label="older")
                    push(done, step, label="gone")
                    service.push_local(lambda: True, lambda: True, label="newer")
                    for _step in range(3):
                        service.undo()
                    self.assertIs(service.redo(), True)
                    changes = []
                    service.set_change_callback(
                        lambda service=service, changes=changes: changes.append(
                            (service.can_redo(), service.undo_label())
                        )
                    )
                    with patch(f"{_UNDO_MODULE}.show_error") as shown:
                        self.assertIs(service.redo(), False)
                        self.assertEqual(shown.call_count, boxes)
                        self.assertEqual(changes[-1], (True, "older"))
                        self.assertIs(service.redo(), True)
                    self.assertEqual(shown.call_count, boxes)
                    self.assertEqual(service.undo_label(), "newer")
                    self.assertIs(service.can_redo(), False)

    def test_an_undo_that_can_no_longer_be_done_stays_on_the_list(self):
        for error in (_target_gone(), HistoryStepRefusedError("The view is gone.")):
            with self.subTest(type(error).__name__):
                service = UndoRedoService()
                service.set_active_bid(BidRef("database", "7"))
                service.push_local(lambda error=error: fail_with(error), lambda: True)
                with patch(f"{_UNDO_MODULE}.show_error"):
                    self.assertIs(service.undo(), False)
                self.assertIs(service.can_undo(), True)

    def test_the_message_for_a_redo_whose_target_is_gone_says_it_was_removed(self):
        self.assertEqual(
            UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE_BECAUSE,
            "The change could not be redone because the page or item it belongs to no "
            "longer exists. It was removed from the redo history.",
        )

    def test_an_automatic_undo_that_cannot_be_submitted_only_logs_and_returns_false(
        self,
    ):
        def failing(_complete):
            raise _submit_failed()

        self.history.push(failing, failing)
        with (
            patch(f"{_UNDO_MODULE}.show_error") as dialog,
            self.assertLogs(self.history.logger, "ERROR") as logged,
        ):
            self.assertIs(self.history.undo(user_initiated=False), False)
        dialog.assert_not_called()
        self.assertEqual(
            [r.getMessage() for r in logged.records],
            ["Error while submitting history mutation"],
        )
        self.assertIsNotNone(logged.records[0].exc_info)
        self.assertTrue(self.history.can_undo())

    def test_an_automatic_redo_that_cannot_be_submitted_only_logs_and_returns_false(
        self,
    ):
        def committed(complete):
            complete(
                QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id=str(uuid.uuid4()),
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                    commit_attempted=True,
                )
            )

        def failing(_complete):
            raise _submit_failed()

        self.history.push(committed, failing)
        self.history.undo()
        with (
            patch(f"{_UNDO_MODULE}.show_error") as dialog,
            self.assertLogs(self.history.logger, "ERROR"),
        ):
            self.assertIs(self.history.redo(user_initiated=False), False)
        dialog.assert_not_called()
        self.assertTrue(self.history.can_redo())

    def test_a_submitted_undo_reports_true(self):
        self.locked = False
        self.history.push(self._submit("undo"), self._submit("redo"))
        self.assertIs(self.history.undo(), True)


class UndoRedoServiceBidLockedRejectionTests(unittest.TestCase):
    """Decision B4: a history replay whose queued write the SQL writer then refused
    with REJECTED / bid_locked (the lock flag was stale when the replay was queued) is
    a plain refusal, like the queue-time ActiveBidLockedError: the entry returns to
    READY on the stack it came from (not dropped, not moved, still replayable once
    the Bid is unlocked), the in-flight guard is released and nothing is logged by the
    service (the coordinator's hook logs the one warning). A CONFLICT outcome drops
    the entry (Phase B)."""

    def setUp(self):
        self.history = UndoRedoService()
        self.history.set_active_bid(BidRef("database", "7"))
        self.submitted = []
        self.changes = 0
        self.history.set_change_callback(self._changed)

    def _changed(self):
        self.changes += 1

    def _submit(self, label):
        def submit(complete):
            self.submitted.append((label, complete))

        return submit

    @staticmethod
    def _result(status, reason=None):
        return QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=str(uuid.uuid4()),
            outcome_status=status,
            rejection_reason=reason,
        )

    def _bid_locked(self):
        return self._result(
            MutationOutcomeStatus.REJECTED, MutationRejectionReason.BID_LOCKED
        )

    def test_a_bid_locked_undo_rejection_keeps_the_entry_ready_and_replayable(self):
        self.history.push(self._submit("undo"), self._submit("redo"))
        entry = self.history._undo_stack[-1]
        self.history.undo()
        self.assertEqual(entry.state, MutationHistoryState.UNDO_PENDING)
        changes_before = self.changes
        refusal = self._bid_locked()
        with self.assertNoLogs(self.history.logger, "WARNING"):
            self.submitted[0][1](refusal)
            self.submitted[0][1](refusal)
        self.assertEqual(self.changes - changes_before, 1)
        self.assertEqual(entry.state, MutationHistoryState.READY)
        self.assertIs(self.history._undo_stack[-1], entry)
        self.assertTrue(self.history.can_undo())
        self.assertFalse(self.history.can_redo())
        # the in-flight guard is released: the same entry replays once unlocked
        self.history.undo()
        self.assertEqual([label for label, _ in self.submitted], ["undo", "undo"])
        self.submitted[1][1](self._result(MutationOutcomeStatus.COMMITTED))
        self.assertEqual(entry.state, MutationHistoryState.READY)
        self.assertTrue(self.history.can_redo())
        self.assertFalse(self.history.can_undo())

    def test_a_bid_locked_redo_rejection_keeps_the_entry_ready_and_replayable(self):
        self.history.push(self._submit("undo"), self._submit("redo"))
        self.history.undo()
        self.submitted[0][1](self._result(MutationOutcomeStatus.COMMITTED))
        entry = self.history._redo_stack[-1]
        self.history.redo()
        self.assertEqual(entry.state, MutationHistoryState.REDO_PENDING)
        with self.assertNoLogs(self.history.logger, "WARNING"):
            self.submitted[1][1](self._bid_locked())
        self.assertEqual(entry.state, MutationHistoryState.READY)
        self.assertIs(self.history._redo_stack[-1], entry)
        self.assertTrue(self.history.can_redo())
        self.assertFalse(self.history.can_undo())
        self.history.redo()
        self.assertEqual(
            [label for label, _ in self.submitted], ["undo", "redo", "redo"]
        )

    def test_a_conflict_outcome_drops_the_entry_instead(self):
        self.history.push(self._submit("undo"), self._submit("redo"))
        entry = self.history._undo_stack[-1]
        self.history.undo()
        self.submitted[0][1](self._result(MutationOutcomeStatus.CONFLICT))
        self.assertNotIn(entry, self.history._undo_stack)
        self.assertNotIn(entry, self.history._redo_stack)
        self.assertFalse(self.history.can_undo())
        self.history.undo()
        self.assertEqual(len(self.submitted), 1)

    def test_a_rejection_without_a_reason_is_also_a_plain_refusal(self):
        self.history.push(self._submit("undo"), self._submit("redo"))
        entry = self.history._undo_stack[-1]
        self.history.undo()
        self.submitted[0][1](self._result(MutationOutcomeStatus.REJECTED))
        self.assertEqual(entry.state, MutationHistoryState.READY)
        self.assertTrue(self.history.can_undo())


_HISTORY_BID = BidRef("database", "7")


def _history_result(status, conflict=None):
    return QueuedMutationResult(
        database_id="database",
        runtime_generation=1,
        operation_id=str(uuid.uuid4()),
        outcome_status=status,
        conflict=conflict,
    )


def _refused():
    return _history_result(
        MutationOutcomeStatus.CONFLICT,
        SynchronizationConflict(
            "database", ResourceRef("takeoff", "10", 7), "changed elsewhere"
        ),
    )


class _RecordingHistory:
    def __init__(self, test):
        self.history = UndoRedoService()
        self.history.set_active_bid(_HISTORY_BID)
        self.submitted = []
        self.changes = 0
        self.history.set_change_callback(self._changed)
        test.addCleanup(self.history.clear)

    def _changed(self):
        self.changes += 1

    def push(self, name, takeoffs=(), annotations=(), dependencies=()):
        def submit(label):
            return lambda complete: self.submitted.append((label, complete))

        self.history.push(
            submit(name + ":undo"),
            submit(name + ":redo"),
            takeoff_targets=tuple(
                TakeoffHistoryTarget(_HISTORY_BID, "20", uid) for uid in takeoffs
            ),
            annotation_targets=tuple(
                AnnotationHistoryTarget(_HISTORY_BID, "20", kind, uid)
                for kind, uid in annotations
            ),
            dependencies=tuple(dependencies),
        )

    def complete_last(self, result):
        self.submitted[-1][1](result)

    def undo_all(self):
        order = []
        while self.history.can_undo():
            self.history.undo()
            order.append(self.submitted[-1][0])
            self.complete_last(_history_result(MutationOutcomeStatus.COMMITTED))
        return order


class RemoteChangeHistoryTests(unittest.TestCase):
    """Phase B: a remote change drops only the history entries that touch an item it
    changed (their own takeoffs and annotations, or a dependency they replay, such as
    the condition a placement used). Entries that record nothing are dropped by any
    remote change, as the whole history was before."""

    def setUp(self):
        self.recorded = _RecordingHistory(self)
        self.history = self.recorded.history

    def test_a_remote_change_keeps_the_entries_that_do_not_touch_it(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", annotations=(("text", "50"),))
        self.recorded.push("c", takeoffs=("11",))
        dropped = self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "10"),)
        )
        self.assertEqual(dropped, 1)
        self.assertEqual(self.recorded.undo_all(), ["c:undo", "b:undo"])

    def test_an_annotation_is_matched_by_its_type_and_uid(self):
        self.recorded.push("a", annotations=(("text", "50"),))
        self.recorded.push("b", annotations=(("arrow", "50"),))
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("annotation", "text/50"),)
        )
        self.assertEqual(self.recorded.undo_all(), ["b:undo"])

    def test_a_touched_entry_is_dropped_from_the_redo_stack_too(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", takeoffs=("11",))
        self.history.undo()
        self.recorded.complete_last(_history_result(MutationOutcomeStatus.COMMITTED))
        self.assertTrue(self.history.can_redo())
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "11"),)
        )
        self.assertFalse(self.history.can_redo())
        self.assertEqual(self.recorded.undo_all(), ["a:undo"])

    def test_an_entry_is_dropped_when_a_dependency_it_replays_changed(self):
        self.recorded.push(
            "place", takeoffs=("10",), dependencies=(("condition", "5"),)
        )
        self.recorded.push("move", takeoffs=("11",))
        self.assertEqual(
            self.history.invalidate_remote_changes(
                _HISTORY_BID, resources=(("condition", "6"),)
            ),
            0,
        )
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("condition", "5"),)
        )
        self.assertEqual(self.recorded.undo_all(), ["move:undo"])

    def test_a_local_step_is_dropped_when_what_it_depends_on_changed(self):
        service = UndoRedoService()
        service.set_active_bid(_HISTORY_BID)
        service.push_local(
            self.fail,
            self.fail,
            takeoff_targets=(TakeoffHistoryTarget(_HISTORY_BID, "20", "10"),),
            dependencies=(("page", "20"),),
        )
        changed = (("page", "20"),)
        self.assertEqual(service.invalidate_remote_changes(_HISTORY_BID, changed), 1)
        self.assertIs(service.can_undo(), False)

    def test_an_unknown_change_of_a_type_drops_every_entry_of_that_type(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", annotations=(("dimension", "51"),))
        self.history.invalidate_remote_changes(
            _HISTORY_BID, unknown_types=("annotation",)
        )
        self.assertEqual(self.recorded.undo_all(), ["a:undo"])

    def test_an_entry_that_records_nothing_is_dropped_by_any_remote_change(self):
        self.recorded.push("scoped", takeoffs=("10",))
        self.recorded.push("unscoped")
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "99"),)
        )
        self.assertEqual(self.recorded.undo_all(), ["scoped:undo"])

    def test_no_change_and_another_bid_drop_nothing(self):
        self.recorded.push("unscoped")
        changes = self.recorded.changes
        self.assertEqual(self.history.invalidate_remote_changes(_HISTORY_BID), 0)
        self.assertEqual(
            self.history.invalidate_remote_changes(
                BidRef("database", "8"), resources=(("takeoff", "10"),)
            ),
            0,
        )
        self.assertEqual(self.recorded.changes, changes)
        self.assertTrue(self.history.can_undo())

    def test_dropping_entries_notifies_once(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", takeoffs=("10",))
        changes = self.recorded.changes
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "10"),)
        )
        self.assertEqual(self.recorded.changes - changes, 1)
        self.assertFalse(self.history.can_undo())

    def test_an_entry_in_flight_is_left_to_its_result(self):
        self.recorded.push("a", takeoffs=("10",))
        self.history.undo()
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "10"),)
        )
        self.recorded.complete_last(_history_result(MutationOutcomeStatus.COMMITTED))
        self.assertTrue(self.history.can_redo())

    def test_a_restored_takeoff_is_matched_by_its_current_uid(self):
        target = TakeoffHistoryTarget(_HISTORY_BID, "20", "10")
        self.history.push(
            lambda complete: None, lambda complete: None, takeoff_targets=(target,)
        )
        self.history.rebind_restored_takeoffs(
            _HISTORY_BID, {("20", "10"): "30"}, (target,)
        )
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "10"),)
        )
        self.assertTrue(self.history.can_undo())
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=(("takeoff", "30"),)
        )
        self.assertFalse(self.history.can_undo())


class LinkedTakeoffHistoryTests(unittest.TestCase):
    """A takeoff that a step links to again is followed, but is not part of the step."""

    def setUp(self):
        self.history = UndoRedoService()
        self.history.set_active_bid(_HISTORY_BID)

    def test_a_linked_takeoff_is_followed_whichever_way_the_step_was_added(self):
        for push in ("push", "push_for_bid", "push_local"):
            with self.subTest(push=push):
                linked = TakeoffHistoryTarget(_HISTORY_BID, "20", "10")
                deleted = TakeoffHistoryTarget(_HISTORY_BID, "20", "10")
                bid = (_HISTORY_BID,) if push == "push_for_bid" else ()
                getattr(self.history, push)(
                    *bid, lambda *_: True, lambda *_: True, linked_takeoffs=(linked,)
                )
                suspended = self.history.suspend_deleted_takeoffs(
                    _HISTORY_BID, (deleted,)
                )
                self.assertFalse(linked.available)
                self.history.rebind_restored_takeoffs(
                    _HISTORY_BID, {("20", "10"): "50"}, suspended
                )
                self.assertEqual((linked.uid, linked.available), ("50", True))
                self.history.clear()
                self.assertFalse(linked.available)

    def test_a_linked_takeoff_of_an_undone_step_is_followed_too(self):
        linked = TakeoffHistoryTarget(_HISTORY_BID, "20", "10")
        self.history.push_local(lambda: True, lambda: True, linked_takeoffs=(linked,))
        self.history.undo()
        self.assertTrue(self.history.can_redo())
        deleted = TakeoffHistoryTarget(_HISTORY_BID, "20", "10")
        suspended = self.history.suspend_deleted_takeoffs(_HISTORY_BID, (deleted,))
        self.assertFalse(linked.available)
        self.history.rebind_restored_takeoffs(
            _HISTORY_BID, {("20", "10"): "50"}, suspended
        )
        self.assertEqual((linked.uid, linked.available), ("50", True))

    def test_a_remote_change_of_a_linked_takeoff_keeps_the_step(self):
        self.history.push_local(
            lambda: True,
            lambda: True,
            takeoff_targets=(TakeoffHistoryTarget(_HISTORY_BID, "20", "11"),),
            linked_takeoffs=(TakeoffHistoryTarget(_HISTORY_BID, "20", "10"),),
        )
        changed = (("takeoff", "10"),)
        self.assertEqual(
            self.history.invalidate_remote_changes(_HISTORY_BID, changed), 0
        )
        self.assertTrue(self.history.can_undo())


class RefusedHistoryTransitionTests(unittest.TestCase):
    """Phase B: an undo or redo the server refuses because its item changed in another
    session first drops only that entry; the older entries stay usable. The refusal's
    one status notice comes from the conflict event, not from the history."""

    def setUp(self):
        self.recorded = _RecordingHistory(self)
        self.history = self.recorded.history

    def test_a_refused_undo_drops_only_its_entry(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", takeoffs=("11",))
        self.history.undo()
        with patch(f"{_UNDO_MODULE}.show_error") as dialog:
            self.recorded.complete_last(_refused())
        dialog.assert_not_called()
        self.assertFalse(self.history.can_redo())
        self.assertEqual(self.recorded.undo_all(), ["a:undo"])

    def test_a_refused_redo_drops_only_its_entry(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", takeoffs=("11",))
        self.recorded.undo_all()
        self.history.redo()
        self.assertEqual(self.recorded.submitted[-1][0], "a:redo")
        self.recorded.complete_last(_refused())
        self.assertFalse(self.history.can_undo())
        self.assertTrue(self.history.can_redo())
        self.history.redo()
        self.assertEqual(self.recorded.submitted[-1][0], "b:redo")

    def test_a_conflict_without_a_conflict_record_is_refused_too(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", takeoffs=("11",))
        self.history.undo()
        self.recorded.complete_last(_history_result(MutationOutcomeStatus.CONFLICT))
        self.assertEqual(self.recorded.undo_all(), ["a:undo"])

    def test_a_late_second_result_changes_nothing(self):
        self.recorded.push("a", takeoffs=("10",))
        self.recorded.push("b", takeoffs=("11",))
        self.history.undo()
        complete = self.recorded.submitted[-1][1]
        complete(_refused())
        complete(_history_result(MutationOutcomeStatus.COMMITTED))
        self.assertFalse(self.history.can_redo())
        self.assertEqual(self.recorded.undo_all(), ["a:undo"])


class LostHistoryTransitionWindowNoticeTests(unittest.TestCase):
    """A window tells the refusals of its own history; the main window tells what
    the window does not take."""

    def setUp(self):
        self.told = []
        self.published = []
        self.takes_it = True
        self.history = UndoRedoService(
            event_bus=SimpleNamespace(
                publish=lambda event, **values: self.published.append((event, values))
            )
        )
        self.history.set_active_bid(_HISTORY_BID)
        self.history.set_lost_edit_notice(self._tell)
        self.submitted = []
        self.history.push(
            self.submitted.append,
            self.submitted.append,
            takeoff_targets=(TakeoffHistoryTarget(_HISTORY_BID, "1", "10"),),
        )

    def _tell(self, result, resources, wording):
        self.told.append((result, resources, wording))
        return self.takes_it

    def test_the_window_gets_the_result_the_items_and_the_wording(self):
        refusal = _history_result(MutationOutcomeStatus.FAILED_BEFORE_COMMIT)
        self.history.undo()
        self.submitted[-1](refusal)
        self.assertEqual(
            self.told,
            [
                (
                    refusal,
                    [("takeoff", "10")],
                    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE,
                )
            ],
        )
        self.assertEqual(self.published, [])

    def test_what_the_window_does_not_take_is_told_on_the_main_window(self):
        self.takes_it = False
        self.history.undo()
        self.submitted[-1](_history_result(MutationOutcomeStatus.FAILED_BEFORE_COMMIT))
        self.assertEqual(len(self.told), 1)
        self.assertEqual(
            self.published,
            [
                (
                    AppEvents.STATUS_NOTICE,
                    {
                        "message": (
                            UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE
                        ),
                        "unsaved_change": True,
                    },
                )
            ],
        )

    LOCAL_REFUSAL = "Your change was not saved. The operation could not be completed."
    LOCKED_REFUSAL = "Your change was not saved. The bid is locked."
    SCALE_REFUSAL = "Your change was not saved. The page scale cannot be used."

    def _local_step(self, action, *, redo, reason=None, takes_it=True):
        """Pushes one local change whose Undo or Redo is the given action."""
        self.setUp()
        self.takes_it = takes_it
        self.submitted.clear()

        def run():
            return action()

        def refusal():
            if reason == "locked":
                return locked_bid_refusal_result("database")
            return refused_local_save_result("database", reason or "")

        step = run if reason is None else LocalHistoryAction(run, refusal)
        self.history.push_local(
            (lambda: True) if redo else step,
            step,
            takeoff_targets=(TakeoffHistoryTarget(_HISTORY_BID, "1", "10"),),
        )
        if redo:
            self.assertIs(self.history.undo(), True)

    def _messages(self):
        shown = []
        for result, resources, wording in self.told:
            report_lost_edit(result, resources, shown.append, wording)
        return shown

    def test_a_refused_local_step_is_told_once_with_the_reason_it_knows(self):
        for action in (lambda: False, lambda: fail_with(LocalChangeRefusedError())):
            for redo in (False, True):
                for reason, message in (
                    (None, self.LOCAL_REFUSAL),
                    ("", self.LOCAL_REFUSAL),
                    ("locked", self.LOCKED_REFUSAL),
                    ("The page scale cannot be used.", self.SCALE_REFUSAL),
                ):
                    with self.subTest(redo=redo, reason=reason):
                        self._local_step(action, redo=redo, reason=reason)
                        with (
                            patch(f"{_UNDO_MODULE}.show_error") as dialog,
                            self.assertNoLogs(_UNDO_MODULE, "WARNING"),
                        ):
                            self.assertIs(
                                self.history.redo() if redo else self.history.undo(),
                                True,
                            )
                        dialog.assert_not_called()
                        self.assertEqual(
                            [(told[1], told[2]) for told in self.told],
                            [([("takeoff", "10")], "")],
                        )
                        self.assertEqual(self._messages(), [message])
                        self.assertEqual(self.published, [])
                        self.assertIs(self.history.can_undo(), True)
                        self.assertIs(self.history.can_redo(), redo)

    def test_a_local_refusal_the_window_does_not_take_is_told_on_the_main_window(self):
        for redo in (False, True):
            with self.subTest(redo=redo):
                self._local_step(lambda: False, redo=redo, takes_it=False)
                self.history.redo() if redo else self.history.undo()
                self.assertEqual(
                    self.published,
                    [
                        (
                            AppEvents.STATUS_NOTICE,
                            {"message": self.LOCAL_REFUSAL, "unsaved_change": True},
                        )
                    ],
                )

    def test_a_local_step_that_fails_is_logged_and_told_with_the_reason_it_knows(self):
        for redo in (False, True):
            for reason, message in (
                (
                    "",
                    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE
                    if redo
                    else UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE,
                ),
                ("locked", self.LOCKED_REFUSAL),
                ("The page scale cannot be used.", self.SCALE_REFUSAL),
            ):
                with self.subTest(redo=redo, reason=reason):
                    self._local_step(
                        lambda: fail_with(_write_failed()), redo=redo, reason=reason
                    )
                    with (
                        patch(f"{_UNDO_MODULE}.show_error") as dialog,
                        self.assertLogs(_UNDO_MODULE, "ERROR") as logs,
                    ):
                        self.history.redo() if redo else self.history.undo()
                    dialog.assert_not_called()
                    self.assertEqual(len(logs.records), 1)
                    self.assertEqual(self._messages(), [message])
                    self.assertEqual(self.published, [])

    def test_a_step_that_refuses_itself_with_a_reason_is_told_without_a_dialog(self):
        def refuse(*_done):
            fail_with(HistoryStepRefusedError("The view is gone."))

        for local in (False, True):
            for redo in (False, True):
                for asked in (True, False):
                    with self.subTest(local=local, redo=redo, asked=asked):
                        self.setUp()
                        if local:
                            self._local_step(refuse, redo=redo)
                        else:
                            self.history.push(
                                (
                                    lambda done: done(
                                        _history_result(MutationOutcomeStatus.COMMITTED)
                                    )
                                )
                                if redo
                                else refuse,
                                refuse,
                            )
                            if redo:
                                self.history.undo()
                        run = self.history.redo if redo else self.history.undo
                        with patch(f"{_UNDO_MODULE}.show_error") as dialog:
                            for _attempt in range(2):
                                self.assertIs(run(user_initiated=asked), False)
                        dialog.assert_not_called()
                        self.assertEqual(
                            self._messages(),
                            ["Your change was not saved. The view is gone."]
                            * ((1 if redo else 2) * asked),
                        )
                        self.assertEqual(self.published, [])
                        self.assertIs(self.history.can_redo(), False)
                        self.assertIs(self.history.undo_waits_for_save(), False)

    def test_a_refused_local_step_nobody_asked_for_is_told_nowhere(self):
        for redo in (False, True):
            with self.subTest(redo=redo):
                self._local_step(lambda: False, redo=redo)
                run = self.history.redo if redo else self.history.undo
                run(user_initiated=False)
                self.assertEqual((self.told, self.published), ([], []))

    def test_a_shared_step_that_refuses_itself_without_a_reason_is_told_nowhere(self):
        self.history.undo()
        self.submitted[-1](_history_result(MutationOutcomeStatus.REJECTED))
        self.assertEqual((self.told, self.published), ([], []))
        self.assertIs(self.history.can_undo(), True)


class LocalRefusalReasonTests(unittest.TestCase):
    """The reason of a refused Access change is named only where it is certain."""

    BID = BidRef("bid.mdb", "7")
    SCALE = "The page scale cannot be used."

    def _reason(self, pages, probe=None, locked=None):
        self.probed = []
        self.asked = []

        def convert(db_path, bid_uid, specs):
            self.probed.append(
                (db_path, bid_uid, [(spec.page_uid, spec.position) for spec in specs])
            )
            return lambda: probe and fail_with(probe)

        def refusal(db_path, bid_uid):
            self.asked.append((db_path, bid_uid))
            return locked

        return local_refusal_result(
            SimpleNamespace(
                locked_bid_refusal=refusal, annotation_specs_at_stored_scale=convert
            ),
            self.BID,
            pages,
        )

    @staticmethod
    def _page(uid, *scale):
        return Page(uid=uid, name=uid, scale_factor1=scale[0], scale_factor2=scale[1])

    def test_a_locked_bid_is_the_reason_before_any_page_is_asked(self):
        locked = locked_bid_refusal_result("bid.mdb")
        self.assertIs(self._reason([self._page("p1", 1.0, 0.0)], locked=locked), locked)
        self.assertEqual((self.asked, self.probed), ([("bid.mdb", "7")], []))

    def test_a_page_scale_is_the_reason_only_when_the_database_refuses_it(self):
        refused = RuntimeError(
            PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT
        )
        usable, unusable = self._page("p1", 0.25, 12.0), self._page("p2", 1.0, 0.0)
        for name, pages, probe, message, probed in (
            ("no page", [], refused, "", []),
            ("page that is gone", [None], refused, "", []),
            ("usable scale", [usable], refused, "", []),
            ("unusable scale", [unusable], refused, self.SCALE, ["p2"]),
            ("one of two", [None, usable, unusable], refused, self.SCALE, ["p2"]),
            ("same scale stored", [unusable], None, "", ["p2"]),
            ("another error", [unusable], _write_failed(), "", ["p2"]),
        ):
            with self.subTest(name):
                result = self._reason(pages, probe)
                self.assertEqual(result.message, message)
                self.assertEqual(
                    self.probed, [("bid.mdb", "7", [(uid, [])]) for uid in probed]
                )
                self.assertEqual(
                    (
                        result.database_id,
                        result.outcome_status,
                        result.commit_attempted,
                    ),
                    ("bid.mdb", MutationOutcomeStatus.REJECTED, False),
                )
                self.assertIsNone(result.rejection_reason)

    def test_without_a_write_service_no_reason_is_known(self):
        result = local_refusal_result(None, self.BID, [self._page("p1", 1.0, 0.0)])
        self.assertEqual(
            (result.database_id, result.outcome_status, result.message),
            ("bid.mdb", MutationOutcomeStatus.REJECTED, ""),
        )


class LostHistoryTransitionNoticeTests(unittest.TestCase):
    """An undo or redo the person asked for that was not stored is told once in
    the status bar."""

    UNDONE = UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE
    REDONE = UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE
    HELD = "This item is being edited by Alice on PC-7."

    def setUp(self):
        self.recorded = _RecordingHistory(self)
        self.history = self.recorded.history
        self.published = []
        self.history._event_bus = SimpleNamespace(
            publish=lambda event, **values: self.published.append((event, values))
        )

    def _lose(self, result, *, redo=False, **options):
        self.recorded.push("a", takeoffs=("10",))
        self.history.undo(**({} if redo else options))
        if redo:
            self.recorded.complete_last(
                _history_result(MutationOutcomeStatus.COMMITTED)
            )
            self.history.redo(**options)
        with patch(f"{_UNDO_MODULE}.show_error") as dialog:
            self.recorded.complete_last(result)
            self.recorded.complete_last(result)
        dialog.assert_not_called()

    @staticmethod
    def _result(status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT, **fields):
        return replace(_history_result(status), **{"message": "secret-7", **fields})

    @staticmethod
    def _notice(message, event=AppEvents.STATUS_NOTICE):
        return [(event, {"message": message, "unsaved_change": True})]

    def test_a_lost_undo_or_redo_is_told_once_and_can_be_tried_again(self):
        for status, reason, told in (
            (MutationOutcomeStatus.FAILED_BEFORE_COMMIT, "secret-7", ""),
            (MutationOutcomeStatus.FAILED_BEFORE_COMMIT, "", ""),
            (MutationOutcomeStatus.CANCELLED_BEFORE_START, "secret-7", " secret-7"),
            (MutationOutcomeStatus.CANCELLED_BEFORE_START, "", ""),
            (MutationOutcomeStatus.REJECTED, "secret-7", ""),
        ):
            for redo, message in ((False, self.UNDONE), (True, self.REDONE)):
                with self.subTest(status=status.value, reason=reason, redo=redo):
                    self.setUp()
                    with self.assertLogs("ost_visualizer", "INFO") as logs:
                        self._lose(self._result(status, message=reason), redo=redo)
                    self.assertEqual(self.published, self._notice(message + told))
                    self.assertEqual(len(logs.records), 1)
                    self.assertNotIn("secret-7", logs.output[0])
                    self.assertEqual(self.history.can_redo(), redo)
                    self.assertEqual(self.history.can_undo(), not redo)

    def test_an_undo_or_redo_of_a_held_item_names_the_holder_and_keeps_the_step(self):
        conflict = SynchronizationConflict(
            "database",
            ResourceRef("takeoff", "10", 7),
            "locked",
            kind=SynchronizationConflictKind.LEASE,
        )
        for status, record in (
            (MutationOutcomeStatus.FAILED_BEFORE_COMMIT, None),
            (MutationOutcomeStatus.CONFLICT, conflict),
        ):
            for redo in (False, True):
                with self.subTest(status=status.value, redo=redo):
                    self.setUp()
                    self._lose(
                        self._result(
                            status,
                            message=self.HELD,
                            conflict=record,
                            lock_holder=LockHolder("Alice", "PC-7"),
                        ),
                        redo=redo,
                    )
                    self.assertEqual(
                        self.published,
                        self._notice(self.HELD, AppEvents.LOCK_REFUSAL_NOTICE),
                    )
                    self.assertEqual(self.history.can_redo(), redo)
                    self.assertEqual(self.history.can_undo(), not redo)
                    again = self.history.redo if redo else self.history.undo
                    self.assertTrue(again())
                    self.recorded.complete_last(
                        _history_result(MutationOutcomeStatus.COMMITTED)
                    )
                    self.assertEqual(self.history.can_redo(), not redo)
                    self.assertEqual(self.history.can_undo(), redo)
                    self.assertEqual(len(self.published), 1)

    def test_a_held_item_without_a_known_holder_keeps_the_step_it_says_it_keeps(self):
        held = SynchronizationConflict(
            "database",
            ResourceRef("takeoff", "10", 7),
            "locked",
            kind=SynchronizationConflictKind.LEASE,
        )
        for redo, message in ((False, self.UNDONE), (True, self.REDONE)):
            with self.subTest(redo=redo):
                self.setUp()
                self._lose(
                    self._result(MutationOutcomeStatus.CONFLICT, conflict=held),
                    redo=redo,
                )
                self.assertEqual(self.published, self._notice(message))
                self.assertEqual(self.history.can_redo(), redo)
                self.assertEqual(self.history.can_undo(), not redo)

    def test_an_item_changed_elsewhere_drops_the_step_in_both_directions(self):
        unnamed = _history_result(MutationOutcomeStatus.CONFLICT)
        for name, result, expected in (
            ("conflict", _refused(), []),
            (
                "conflict without a record",
                replace(unnamed, message="A rule refused it."),
                self._notice("Your change was not saved. A rule refused it."),
            ),
        ):
            for redo in (False, True):
                with self.subTest(name, redo=redo):
                    self.setUp()
                    self._lose(result, redo=redo)
                    self.assertFalse(self.history.can_undo())
                    self.assertFalse(self.history.can_redo())
                    self.assertEqual(self.published, expected)

    def test_an_undo_lost_after_the_history_was_cleared_is_told_without_the_history(
        self,
    ):
        self.recorded.push("a", takeoffs=("10",))
        self.history.undo()
        self.history.clear()
        for _delivery in range(2):
            self.recorded.complete_last(self._result(message="A rule refused it."))
        self.assertEqual(
            self.published,
            self._notice("Your change was not saved. A rule refused it."),
        )

    def test_an_undo_told_elsewhere_or_not_lost_says_nothing(self):
        rejected = MutationOutcomeStatus.REJECTED
        for name, result, options in (
            ("changed elsewhere", _refused(), {}),
            ("committed", _history_result(MutationOutcomeStatus.COMMITTED), {}),
            ("told by the close", self._result(outlasted_a_close=True), {}),
            ("refused by the action itself", self._result(rejected, message=""), {}),
            ("not asked by the person", self._result(), {"user_initiated": False}),
        ):
            with self.subTest(name):
                self.setUp()
                self._lose(result, **options)
                self.assertEqual(self.published, [])

    def test_a_step_a_locked_bid_refuses_is_told_once_with_the_reason(self):
        locked = "Your change was not saved. The bid is locked."
        for name, fields in (
            ("answered", {}),
            ("without a message", {"message": ""}),
            ("after a slow save", {"outlasted_a_close": True}),
        ):
            for redo in (False, True):
                with self.subTest(name, redo=redo):
                    self.setUp()
                    self._lose(
                        self._result(
                            MutationOutcomeStatus.REJECTED,
                            rejection_reason=MutationRejectionReason.BID_LOCKED,
                            **fields,
                        ),
                        redo=redo,
                    )
                    self.assertEqual(self.published, self._notice(locked))
                    self.assertEqual(self.history.can_redo(), redo)
                    self.assertEqual(self.history.can_undo(), not redo)

    def test_a_step_a_locked_bid_refuses_at_once_is_told_when_the_person_asked(self):
        def refuse(_complete):
            raise ActiveBidLockedError

        for user_initiated in (True, False):
            with self.subTest(user_initiated=user_initiated):
                self.published.clear()
                self.history.push_for_bid(_HISTORY_BID, refuse, refuse)
                self.assertFalse(self.history.undo(user_initiated=user_initiated))
                self.assertEqual(
                    self.published,
                    self._notice("Your change was not saved. The bid is locked.")
                    if user_initiated
                    else [],
                )
                self.assertTrue(self.history.can_undo())

    def test_an_entry_that_tells_its_refusals_itself_is_not_told_again(self):
        for options, expected in (
            ({"tells_refusals": True}, []),
            ({}, self._notice(self.UNDONE)),
        ):
            with self.subTest(options):
                self.published.clear()
                submitted = []
                self.history.push_for_bid(
                    _HISTORY_BID, submitted.append, submitted.append, **options
                )
                self.history.undo()
                submitted[-1](self._result(MutationOutcomeStatus.REJECTED))
                self.assertEqual(self.published, expected)

    def test_an_entry_that_tells_its_refusals_itself_gives_its_reason_on_redo(self):
        submitted = []
        self.history.push_for_bid(
            _HISTORY_BID, submitted.append, submitted.append, tells_refusals=True
        )
        self.history.undo()
        submitted[-1](_history_result(MutationOutcomeStatus.COMMITTED))
        self.history.redo(user_initiated=False)
        refusal = self._result(MutationOutcomeStatus.REJECTED, message="Ask again.")
        submitted[-1](refusal)
        self.assertEqual(self.published, [])
        self.history.redo()
        for _delivery in range(2):
            submitted[-1](refusal)
        self.assertEqual(
            self.published, [(AppEvents.STATUS_NOTICE, {"message": "Ask again."})]
        )


class RemoteChangeMappingTests(unittest.TestCase):
    def test_changed_items_map_to_history_identities(self):
        self.assertEqual(
            remote_content_history_changes(
                ["takeoffs", "annotations", "pages"],
                {"takeoffs": ["10"], "annotations": ["text/50"], "pages": ["20"]},
            ),
            (
                (("annotation", "text/50"), ("page", "20"), ("takeoff", "10")),
                (),
            ),
        )

    def test_condition_and_area_families_name_their_items(self):
        self.assertEqual(
            remote_content_history_changes(
                ["conditions", "areas"], {"conditions": ["5"], "areas": ["6"]}
            ),
            ((("area", "6"), ("condition", "5")), ()),
        )
        self.assertEqual(
            remote_content_history_changes(["pages"], None), ((), ("page",))
        )

    def test_a_family_without_item_uids_is_an_unknown_kind(self):
        self.assertEqual(
            remote_content_history_changes(["takeoffs", "layers"], {"takeoffs": []}),
            ((), ("layer", "takeoff")),
        )

    def test_condition_changes_name_their_conditions(self):
        self.assertEqual(
            condition_history_changes(["5", "6"], ["update"]),
            ((("condition", "5"), ("condition", "6")), ()),
        )
        self.assertEqual(condition_history_changes([], []), ((), ("condition",)))

    def test_a_condition_delete_or_refresh_also_drops_takeoff_and_annotation_entries(
        self,
    ):
        for operation in ("delete", "bulk_refresh"):
            with self.subTest(operation=operation):
                self.assertEqual(
                    condition_history_changes(["5"], [operation]),
                    ((("condition", "5"),), ("takeoff", "annotation")),
                )


class _HistoryModel:
    """One session over a model server: local edits push history entries, other
    sessions change items, and their changes reach this session's version cache only
    when it polls. A history write sends the cached version of its item and of the
    condition it replays, and the server refuses it when either changed first."""

    TAKEOFFS = ("t1", "t2", "t3", "t4")
    CONDITIONS = ("c1", "c2")
    DEPENDENT_SHARE = 0.5

    def __init__(self, rng):
        self.rng = rng
        self.step = 0
        self.server = {item: [0, 0] for item in (*self.TAKEOFFS, *self.CONDITIONS)}
        self.cache = dict.fromkeys(self.server, 0)
        self.remote_steps = {item: [] for item in self.server}
        self.unpolled = set()
        self.history = UndoRedoService()
        self.history.set_active_bid(_HISTORY_BID)
        self.meta = {}
        self.problems = []
        self.writes = 0

    def kind(self, item):
        return "condition" if item in self.CONDITIONS else "takeoff"

    def entries(self):
        return [
            *self.history._undo_stack,
            *self.history._redo_stack,
        ]

    def _write(self, entry_name, value, complete):
        meta = self.meta[entry_name]
        items = (meta["item"], *meta["deps"])
        stale = [item for item in items if self.cache[item] != self.server[item][1]]
        if stale:
            if not any(item in self.unpolled for item in stale):
                self.problems.append(f"{self.step}: needless refusal of {entry_name}")
            complete(_refused())
            return
        later = [
            item
            for item in items
            for remote_step in self.remote_steps[item]
            if remote_step > meta["created"]
        ]
        if later:
            self.problems.append(
                f"{self.step}: {entry_name} wrote over remote changes of {later}"
            )
        self.writes += 1
        self.server[meta["item"]] = [value, self.server[meta["item"]][1] + 1]
        self.cache[meta["item"]] = self.server[meta["item"]][1]
        complete(_history_result(MutationOutcomeStatus.COMMITTED))

    def local_edit(self):
        item = self.rng.choice(self.TAKEOFFS)
        if self.cache[item] != self.server[item][1]:
            return
        old = self.server[item][0]
        new = old + 1
        self.server[item] = [new, self.server[item][1] + 1]
        self.cache[item] = self.server[item][1]
        name = f"e{self.step}"
        deps = (
            (self.rng.choice(self.CONDITIONS),)
            if self.rng.random() < self.DEPENDENT_SHARE
            else ()
        )
        self.meta[name] = {"item": item, "deps": deps, "created": self.step}
        self.history.push(
            lambda complete, name=name, old=old: self._write(name, old, complete),
            lambda complete, name=name, new=new: self._write(name, new, complete),
            takeoff_targets=(TakeoffHistoryTarget(_HISTORY_BID, "20", item),),
            dependencies=tuple(("condition", dep) for dep in deps),
        )

    def remote_change(self):
        item = self.rng.choice(tuple(self.server))
        self.server[item] = [self.server[item][0] + 100, self.server[item][1] + 1]
        self.remote_steps[item].append(self.step)
        self.unpolled.add(item)

    def poll(self):
        if not self.unpolled:
            return
        before = {id(entry): entry for entry in self.entries()}
        changed = sorted(self.unpolled)
        for item in changed:
            self.cache[item] = self.server[item][1]
        self.unpolled.clear()
        self.history.invalidate_remote_changes(
            _HISTORY_BID, resources=[(self.kind(item), item) for item in changed]
        )
        after = {id(entry) for entry in self.entries()}
        identities = {(self.kind(item), item) for item in changed}
        for key, entry in before.items():
            if key not in after and not entry.identities() & identities:
                self.problems.append(f"{self.step}: a poll dropped an untouched entry")

    def transition(self, undoing):
        if not (self.history.can_undo() if undoing else self.history.can_redo()):
            return
        count = len(self.entries())
        writes = self.writes
        if undoing:
            self.history.undo()
        else:
            self.history.redo()
        if self.writes - writes > 1:
            self.problems.append(f"{self.step}: one transition wrote twice")
        if self.writes == writes and len(self.entries()) != count - 1:
            self.problems.append(
                f"{self.step}: a refusal did not drop exactly one entry"
            )

    def run(self, steps):
        actions = (
            self.local_edit,
            self.remote_change,
            self.poll,
            lambda: self.transition(True),
            lambda: self.transition(False),
        )
        for self.step in range(1, steps + 1):
            self.rng.choice(actions)()
        return self.problems


def history_hunt(seed, steps=60):
    return _HistoryModel(NonCryptographicRandom(seed)).run(steps)


class UncertainSaveHistoryTests(unittest.TestCase):
    """An uncertain save clears every window's list; the main window keeps its own only
    while it shows another database."""

    def setUp(self):
        self.main, self.first, self.second = (UndoRedoService() for _ in range(3))
        self.main.set_active_bid(BidRef("a.mdb", "1"))
        self.first.set_active_bid(BidRef("a.mdb", "2"))
        self.second.set_active_bid(BidRef("sql-db", "3"))
        for window in (self.first, self.second):
            window.join_main_window(self.main)

    def fill(self, *histories):
        for history in histories:
            history.push_local(lambda: True, lambda: True)

    def steps(self):
        return tuple(
            history.can_undo() for history in (self.main, self.first, self.second)
        )

    def test_the_answer_names_whose_steps_were_lost(self):
        main, first, second = self.main, self.first, self.second
        for saver, filled, answer in (
            (main, (main, first, second), (True, True)),
            (first, (main, first, second), (True, True)),
            (main, (main,), (True, False)),
            (first, (first,), (True, False)),
            (main, (second,), (False, True)),
            (first, (main,), (False, True)),
            (first, (second,), (False, True)),
            (main, (), (False, False)),
            (first, (), (False, False)),
        ):
            with self.subTest(saver=saver, filled=filled):
                self.fill(*filled)
                self.assertEqual(saver.clear_after_uncertain_save("A.MDB"), answer)
                self.assertEqual(self.steps(), (False, False, False))

    def test_only_a_main_window_with_another_database_keeps_its_steps(self):
        for saver, answer in ((self.main, (False, True)), (self.first, (True, True))):
            with self.subTest(saver=saver):
                self.fill(self.first, self.second)
                if not self.main.can_undo():
                    self.fill(self.main)
                self.assertEqual(saver.clear_after_uncertain_save("b.mdb"), answer)
                self.assertEqual(self.steps(), (True, False, False))

    def test_a_queued_undo_in_another_window_ends_without_a_step(self):
        completions = []
        self.second.push(completions.append, completions.append)
        self.assertIs(self.second.undo(), True)
        self.assertEqual(self.main.clear_after_uncertain_save("a.mdb"), (False, True))
        completions[0](
            QueuedMutationResult(
                database_id="sql-db",
                runtime_generation=1,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.COMMITTED,
                commit_attempted=True,
            )
        )
        self.assertFalse(
            self.second.can_undo()
            or self.second.can_redo()
            or self.second.undo_waits_for_save()
        )


class HistoryRemoteChangeHuntTests(unittest.TestCase):
    def test_random_edits_remote_changes_and_undo_follow_the_rules(self):
        for seed in range(300):
            with self.subTest(seed=seed):
                self.assertEqual(history_hunt(seed), [])
