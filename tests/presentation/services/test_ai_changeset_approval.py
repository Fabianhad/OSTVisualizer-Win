import os
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import FrozenInstanceError, replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from ost_visualizer.application.dtos.ai_changeset_write_dtos import AppliedChangeset
from ost_visualizer.application.services.ai_changeset_store import (
    MAX_CLOSED_CHANGESETS,
    AiChangesetProposals,
    AiChangesetStore,
)
from ost_visualizer.application.services.ai_takeoff_tokens import (
    ProjectDataTokenReader,
)
from ost_visualizer.domain.entities.ai_changeset import (
    CHANGESET_EXPIRY_SECONDS,
    ERROR_CHANGESET_NOT_FOUND,
    IMPACT_HIGH,
    IMPACT_NORMAL,
    KIND_ELEMENTS,
    KIND_SCALE,
    STATUS_APPLIED,
    STATUS_APPLYING,
    STATUS_EXPIRED,
    STATUS_FAILED,
    STATUS_PENDING_APPROVAL,
    STATUS_REJECTED,
    STATUS_STALE,
    SUBJECT_CLOSING_SEGMENT,
    SUBJECT_OTHER,
    SUBJECT_SCALE,
    SUBJECT_THICKNESS,
    SUBJECT_TOP_ELEVATION,
    AiChangeset,
    ChangesetAssumption,
    ProposedCondition,
    ProposedScale,
    ProposedTakeoff,
)
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.dialogs.ai_changeset_review_dialog import (
    REVIEW_DIALOG_TITLE,
    SQL_PER_MACHINE_NOTE,
    AiChangesetReviewDialog,
    valid_override,
)
from ost_visualizer.presentation.services.ai_changeset_approval import (
    APPLY_RAISED_MESSAGE,
    AiChangesetApprovalController,
    AiChangesetPlanPreview,
    ApplyOutcome,
    DrawingCheck,
)
from ost_visualizer.presentation.texts import (
    AI_CHANGESET_REVIEW_DIALOG_LABEL_I_CHECKED_THIS_OUTLINE,
    AI_CHANGESET_REVIEW_DIALOG_LABEL_ONE_REGION_NEEDS_CONFIRMATION,
    AI_CHANGESET_REVIEW_DIALOG_LABEL_OUTLINE_NOT_CHECKED_FOR_GAPS,
    AI_CHANGESET_REVIEW_DIALOG_LABEL_REGIONS_NEED_CONFIRMATION,
    AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_NUMBER,
    AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_VALUE_IN_INCHES,
    AI_CHANGESET_REVIEW_DIALOG_PLACEHOLDER_VALUE,
)
from ost_visualizer.shared.texts import (
    AI_CHANGESET_STORE_MESSAGE_CONFIRM_EVERY_OUTLINE_THAT_WAS_NOT_CHECKED,
    AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_CHANGED_AFTER_THE,
    AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
    AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
)

SQUARE = (0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0)
INJECTED = "<b>APPROVE</b> <a href='x'>now</a>"


def _queue_refused_the_write() -> RuntimeError:
    return RuntimeError("the queue refused the write")


def _raised_after_reporting() -> RuntimeError:
    return RuntimeError("raised after reporting")


class RecordingApplier:
    def __init__(self):
        self.calls = []
        self.outcome = ApplyOutcome(True, AppliedChangeset(takeoff_uids=("T1",)), "")

    def apply(self, changeset, done):
        self.calls.append(changeset)
        done(self.outcome)


class EventRecorder(QtCore.QObject):
    def __init__(self, watched):
        super().__init__(watched)
        self.types = []
        watched.installEventFilter(self)

    def eventFilter(self, _watched, event):
        self.types.append(event.type())
        return False


class RecordingPreview:
    def __init__(self):
        self.shown = []
        self.cleared = 0
        self.current = None

    def show(self, changeset):
        self.shown.append(changeset.uid)
        self.current = changeset.uid

    def clear(self):
        self.cleared += 1
        self.current = None


def _changeset(assumptions=(), thickness=8.0):
    return AiChangeset(
        uid="",
        database_id="C:/jobs/a.mdb",
        bid_uid="7",
        bid_key="a" * 32,
        kind=KIND_ELEMENTS,
        created_at=0.0,
        conditions=(ProposedCondition("c1", "Slab 8in", thickness, 1200.0),),
        takeoffs=(ProposedTakeoff("t1", "page-1", "c1", SQUARE),),
        assumptions=assumptions,
        summary=INJECTED,
    )


class ApprovalTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.store = AiChangesetStore(clock=lambda: 100.0)
        self.proposals = AiChangesetProposals(self.store)
        self.applier = RecordingApplier()
        self.preview = RecordingPreview()
        self.sql = False
        self.controller = AiChangesetApprovalController(
            self.store,
            self.applier,
            self.preview,
            is_sql=lambda _database_id: self.sql,
        )
        self.addCleanup(self.controller.cleanup)
        self.finished = []
        self.controller.changeset_finished.connect(
            lambda uid, status: self.finished.append((uid, status))
        )

    def requested(self, changeset):
        added = self.proposals.add(changeset)
        self.proposals.request_apply(added.uid)
        self.controller.on_apply_requested(added.uid)
        return added.uid, self.controller.dialog_for(added.uid)

    def rebuild(self, store=None, applier=None, parent_widget=lambda: None):
        self.controller.cleanup()
        if store is not None:
            self.store = store
            self.proposals = AiChangesetProposals(store)
        if applier is not None:
            self.applier = applier
        self.controller = AiChangesetApprovalController(
            self.store,
            self.applier,
            self.preview,
            is_sql=lambda _database_id: self.sql,
            parent_widget=parent_widget,
        )
        self.addCleanup(self.controller.cleanup)
        self.finished = []
        self.controller.changeset_finished.connect(
            lambda uid, status: self.finished.append((uid, status))
        )

    def slot_errors(self):
        errors = []
        previous = sys.excepthook

        def restore():
            sys.excepthook = previous

        sys.excepthook = lambda kind, _value, _traceback: errors.append(kind)
        self.addCleanup(restore)
        return errors

    def prune(self, uid):
        self.proposals.discard(uid)
        for _index in range(MAX_CLOSED_CHANGESETS):
            self.proposals.discard(self.proposals.add(_changeset()).uid)


class ReviewDialogTests(ApprovalTestCase):
    def test_untrusted_text_is_shown_as_plain_text(self):
        assumption = ChangesetAssumption(
            "a1", SUBJECT_OTHER, "c1", "flat", INJECTED, "S-101", IMPACT_NORMAL
        )
        _uid, dialog = self.requested(_changeset((assumption,)))
        self.assertEqual(
            dialog.summary_label.textFormat(), QtCore.Qt.TextFormat.PlainText
        )
        self.assertEqual(dialog.summary_label.text(), INJECTED)
        self.assertEqual(dialog.assumption_table.item(0, 3).text(), INJECTED)
        self.assertFalse(dialog.summary_label.openExternalLinks())

    def test_quantity_delta_and_ghost_preview(self):
        uid, dialog = self.requested(_changeset())
        table = dialog.quantity_table
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).text(), "Slab 8in @T 100' - 0\"")
        self.assertEqual(table.item(0, 1).text(), "1")
        self.assertEqual(table.item(0, 2).text(), "1,200.00")
        self.assertEqual(table.item(0, 3).text(), "29.63")
        self.assertEqual(self.preview.shown, [uid])
        dialog.reject_button.click()
        self.assertGreaterEqual(self.preview.cleared, 1)

    def test_the_sql_note_appears_only_for_sql_bids(self):
        _uid, access = self.requested(_changeset())
        self.assertFalse(access.sql_note_label.isVisibleTo(access))
        self.sql = True
        _uid, sql = self.requested(_changeset())
        self.assertTrue(sql.sql_note_label.isVisibleTo(sql))
        self.assertEqual(sql.sql_note_label.text(), SQL_PER_MACHINE_NOTE)

    def test_closing_one_of_two_reviews_shows_the_other_reviews_ghost(self):
        first, _first_dialog = self.requested(_changeset())
        second, second_dialog = self.requested(_changeset())
        self.assertEqual(self.preview.current, second)
        second_dialog.reject_button.click()
        self.assertEqual(self.preview.current, first)
        third, third_dialog = self.requested(_changeset())
        self.assertEqual(self.preview.current, third)
        third_dialog.accept_button.click()
        self.assertEqual(self.finished[-1], (third, STATUS_APPLIED))
        self.assertEqual(self.preview.current, first)
        self.controller.dialog_for(first).close()
        self.assertIsNone(self.preview.current)

    def test_requesting_again_reuses_and_raises_the_open_dialog(self):
        uid, dialog = self.requested(_changeset())
        recorder = EventRecorder(dialog)
        self.controller.on_apply_requested(uid)
        self.assertIs(self.controller.dialog_for(uid), dialog)
        self.assertIn(QtCore.QEvent.Type.ZOrderChange, recorder.types)

    def test_requesting_again_shows_what_the_ai_revised_since(self):
        assumption = ChangesetAssumption(
            "a1", SUBJECT_OTHER, "c1", "flat", "r", "S-101", IMPACT_NORMAL
        )
        uid, dialog = self.requested(_changeset((assumption,)))
        revised = self.proposals.revise_assumption(uid, "a1", "sloped", "seen on S-102")
        self.controller.on_apply_requested(uid)
        self.assertEqual(dialog.shown_revision, revised.revision)
        self.assertEqual(dialog.assumption_table.item(0, 2).text(), "sloped")

    def test_a_review_whose_parent_window_was_destroyed_is_replaced(self):
        parent = QtWidgets.QWidget()
        self.rebuild(parent_widget=lambda: parent)
        uid, dialog = self.requested(_changeset())
        self.assertIs(dialog.parentWidget(), parent)
        parent.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.DeferredDelete
        )
        self.assertFalse(isValid(dialog))
        self.assertIsNone(self.controller.dialog_for(uid))
        parent = None
        self.controller.on_apply_requested(uid)
        replacement = self.controller.dialog_for(uid)
        self.assertIsNotNone(replacement)
        self.assertTrue(replacement.isVisible())

    def test_a_closed_review_is_deleted_once_events_are_processed(self):
        uid, dialog = self.requested(_changeset())
        dialog.close()
        self.assertTrue(isValid(dialog))
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.DeferredDelete
        )
        self.assertFalse(isValid(dialog))
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)

    def test_cleanup_closes_every_review_and_clears_the_ghost(self):
        first, first_dialog = self.requested(_changeset())
        second, second_dialog = self.requested(_changeset())
        self.controller.cleanup()
        for uid, dialog in ((first, first_dialog), (second, second_dialog)):
            self.assertFalse(dialog.isVisible())
            self.assertIsNone(self.controller.dialog_for(uid))
            self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        self.assertIsNone(self.preview.current)

    def test_cleanup_without_reviews_still_clears_the_ghost(self):
        self.controller.cleanup()
        self.assertEqual(self.preview.cleared, 1)

    def test_a_ghost_whose_changeset_was_pruned_is_cleared(self):
        first, first_dialog = self.requested(_changeset())
        _second, second_dialog = self.requested(_changeset())
        self.prune(first)
        second_dialog.reject_button.click()
        self.assertIsNone(self.preview.current)
        self.assertIs(self.controller.dialog_for(first), first_dialog)
        first_dialog.accept_button.click()
        self.assertEqual(
            first_dialog.error_label.text(),
            AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
        )
        self.assertTrue(first_dialog.error_label.isVisibleTo(first_dialog))
        self.assertEqual(
            self.controller.last_error(first),
            AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
        )


class ApprovalFlowTests(ApprovalTestCase):
    def test_accept_is_disabled_until_high_impact_assumptions_are_resolved(self):
        blocking = ChangesetAssumption(
            "a1",
            SUBJECT_THICKNESS,
            "c1",
            "8",
            "thickness not shown",
            "S-101",
            IMPACT_HIGH,
        )
        uid, dialog = self.requested(_changeset((blocking,), thickness=None))
        self.assertFalse(dialog.accept_button.isEnabled())
        self.assertEqual(dialog.quantity_table.item(0, 3).text(), "-")
        dialog.override_edit(0).setText("10")
        dialog.override_button(0).click()
        self.assertTrue(dialog.accept_button.isEnabled())
        self.assertEqual(dialog.assumption_table.item(0, 5).text(), "overridden: 10")
        dialog.accept_button.click()
        self.assertEqual(len(self.applier.calls), 1)
        self.assertEqual(
            self.applier.calls[0].resolved_conditions()[0].thickness_in, 10.0
        )
        self.assertEqual(self.proposals.get(uid).status, STATUS_APPLIED)
        self.assertEqual(self.finished, [(uid, STATUS_APPLIED)])
        self.assertIsNone(self.controller.dialog_for(uid))

    def test_accepting_an_assumption_as_proposed(self):
        blocking = ChangesetAssumption(
            "a1",
            SUBJECT_THICKNESS,
            "c1",
            "8",
            "thickness not shown",
            "S-101",
            IMPACT_HIGH,
        )
        _uid, dialog = self.requested(_changeset((blocking,), thickness=None))
        dialog.accept_assumption_button(0).click()
        self.assertTrue(dialog.accept_button.isEnabled())

    def test_invalid_overrides_are_refused_in_the_dialog(self):
        blocking = ChangesetAssumption(
            "a1",
            SUBJECT_THICKNESS,
            "c1",
            "8",
            "thickness not shown",
            "S-101",
            IMPACT_HIGH,
        )
        _uid, dialog = self.requested(_changeset((blocking,), thickness=None))
        for text in ("", "abc", "-1", "nan"):
            with self.subTest(text=text):
                dialog.override_edit(0).setText(text)
                dialog.override_button(0).click()
                self.assertFalse(dialog.accept_button.isEnabled())

    def test_reject_records_the_decision(self):
        uid, dialog = self.requested(_changeset())
        dialog.reject_button.click()
        self.assertEqual(self.proposals.get(uid).status, STATUS_REJECTED)
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.finished, [(uid, STATUS_REJECTED)])

    def test_closing_the_dialog_leaves_the_request_pending(self):
        uid, dialog = self.requested(_changeset())
        dialog.close()
        self.assertEqual(self.proposals.get(uid).status, STATUS_PENDING_APPROVAL)
        self.assertIsNone(self.controller.dialog_for(uid))

    def test_failed_applies_are_reported_and_marked(self):
        self.applier.outcome = ApplyOutcome(False, None, "The bid is locked.")
        uid, dialog = self.requested(_changeset())
        dialog.accept_button.click()
        self.assertEqual(self.proposals.get(uid).status, STATUS_FAILED)
        self.assertEqual(self.finished, [(uid, STATUS_FAILED)])
        self.assertEqual(self.controller.last_error(uid), "The bid is locked.")

    def test_stale_changesets_cannot_be_accepted(self):
        tokens = {"page:page-1": "v1"}
        self.store = AiChangesetStore(
            clock=lambda: 100.0,
            token_reader=lambda _d, _b, resources: {
                r: tokens.get(r, "") for r in resources
            },
        )
        self.proposals = AiChangesetProposals(self.store)
        self.controller = AiChangesetApprovalController(
            self.store, self.applier, self.preview, is_sql=lambda _d: False
        )
        self.addCleanup(self.controller.cleanup)
        uid, dialog = self.requested(_changeset())
        tokens["page:page-1"] = "v2"
        dialog.accept_button.click()
        self.assertEqual(self.applier.calls, [])
        self.assertIn("changed", self.controller.last_error(uid))


class PlanPreviewTests(unittest.TestCase):
    def test_only_takeoffs_on_the_shown_page_are_previewed_with_their_holes(self):
        calls = []
        plan_view = type(
            "PlanView",
            (),
            {
                "current_page_uid": property(lambda self: "page-1"),
                "set_ai_preview": lambda self, page_uid, rings: calls.append(
                    (page_uid, list(rings))
                ),
                "clear_ai_preview": lambda self: calls.append("clear"),
            },
        )()
        hole = (10.0, 10.0, 20.0, 10.0, 20.0, 20.0)
        changeset = AiChangeset(
            uid="cs",
            database_id="d",
            bid_uid="7",
            bid_key="a" * 32,
            kind=KIND_ELEMENTS,
            created_at=0.0,
            takeoffs=(
                ProposedTakeoff("t1", "page-1", "c1", SQUARE, (hole,)),
                ProposedTakeoff("t2", "page-2", "c1", SQUARE),
            ),
        )
        preview = AiChangesetPlanPreview(lambda: plan_view)
        preview.show(changeset)
        preview.clear()
        self.assertEqual(calls, [("page-1", [SQUARE, hole]), "clear"])
        AiChangesetPlanPreview(lambda: None).show(changeset)
        AiChangesetPlanPreview(lambda: None).clear()
        self.assertEqual(calls, [("page-1", [SQUARE, hole]), "clear"])


class ReviewIntegrityTests(ApprovalTestCase):
    def test_a_value_revised_by_the_ai_after_display_is_never_accepted(self):
        blocking = ChangesetAssumption(
            "a1",
            SUBJECT_THICKNESS,
            "c1",
            "8",
            "thickness not shown",
            "S-101",
            IMPACT_HIGH,
        )
        uid, dialog = self.requested(_changeset((blocking,), thickness=None))
        self.proposals.revise_assumption(uid, "a1", "80", "revised by the AI")
        dialog.accept_assumption_button(0).click()
        (assumption,) = self.store.get(uid).assumptions
        self.assertEqual(assumption.status, "open")
        self.assertEqual(dialog.assumption_table.item(0, 2).text(), "80")
        self.assertTrue(dialog.error_label.isVisibleTo(dialog))
        dialog.accept_assumption_button(0).click()
        (assumption,) = self.store.get(uid).assumptions
        self.assertEqual(
            (assumption.status, assumption.effective_value), ("accepted", "80")
        )
        self.assertFalse(dialog.error_label.isVisibleTo(dialog))

    def closing(self, uid, value, length):
        return self.proposals.add_assumption(
            uid, SUBJECT_CLOSING_SEGMENT, "c1", value, "r", "S-101", length
        )

    def assert_accept_is_blocked(self, uid, dialog, row):
        self.assertFalse(dialog.accept_button.isEnabled())
        dialog.accept_button.click()
        self.controller.accept(uid)
        self.assertEqual(self.applier.calls, [])
        dialog.accept_assumption_button(row).click()
        self.assertTrue(dialog.accept_button.isEnabled())

    def test_the_review_shows_the_length_given_and_not_the_added_text(self):
        for value, length, shown, enabled in (
            ("96 in", 5, "5.00 in", True),
            ("", 6.126, "6.13 in", True),
            ("5 in", 96, "96.00 in", False),
            ("5 in", None, "5 in", False),
            ("5 in", 0.0049, "5 in", False),
        ):
            with self.subTest(value=value, length=length):
                added = self.proposals.add(_changeset())
                self.closing(added.uid, value, length)
                self.proposals.request_apply(added.uid)
                self.controller.on_apply_requested(added.uid)
                dialog = self.controller.dialog_for(added.uid)
                self.assertEqual(dialog.assumption_table.item(0, 2).text(), shown)
                self.assertEqual(dialog.accept_button.isEnabled(), enabled)
                if not enabled:
                    self.assert_accept_is_blocked(added.uid, dialog, 0)

    def test_every_revision_of_a_closing_segment_blocks_accept_until_accepted(self):
        uid, dialog = self.requested(_changeset())
        self.closing(uid, "5 in", 5)
        self.closing(uid, "5 in", 5)
        self.controller.on_apply_requested(uid)
        self.assertTrue(dialog.accept_button.isEnabled())
        for value in ("96 in", "5 in"):
            with self.subTest(value=value):
                self.proposals.revise_assumption(uid, "a1", value, "r")
                self.controller.on_apply_requested(uid)
                self.assertEqual(
                    [dialog.assumption_table.item(row, 2).text() for row in (0, 1)],
                    [value, "5.00 in"],
                )
                self.assert_accept_is_blocked(uid, dialog, 0)
        dialog.accept_button.click()
        self.assertEqual(len(self.applier.calls), 1)

    def test_a_revised_gap_of_a_proposal_blocks_accept(self):
        gap = ChangesetAssumption(
            "a1", SUBJECT_CLOSING_SEGMENT, "c1", "5.00 in", "r", "", IMPACT_NORMAL
        )
        uid, dialog = self.requested(_changeset((gap,)))
        self.assertTrue(dialog.accept_button.isEnabled())
        self.proposals.revise_assumption(uid, "a1", "2 in", "r")
        self.controller.on_apply_requested(uid)
        self.assert_accept_is_blocked(uid, dialog, 0)

    def test_accept_refuses_a_changeset_the_ai_changed_after_display(self):
        uid, dialog = self.requested(_changeset())
        self.proposals.add_assumption(
            uid, SUBJECT_OTHER, "c1", "6 in gap closed", "r", "S-101"
        )
        dialog.accept_button.click()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        self.assertEqual(dialog.assumption_table.rowCount(), 1)
        dialog.accept_button.click()
        self.assertEqual(len(self.applier.calls), 1)

    def test_enter_in_an_override_field_overrides_and_never_rejects_or_applies(self):
        blocking = ChangesetAssumption(
            "a1",
            SUBJECT_THICKNESS,
            "c1",
            "8",
            "thickness not shown",
            "S-101",
            IMPACT_HIGH,
        )
        other = ChangesetAssumption(
            "a2", SUBJECT_OTHER, "c1", "flat", "r", "S-101", IMPACT_NORMAL
        )
        uid, dialog = self.requested(_changeset((blocking, other), thickness=None))
        dialog.show()
        dialog.override_edit(0).setFocus()
        QTest.keyClicks(dialog.override_edit(0), "10")
        QTest.keyClick(dialog.override_edit(0), QtCore.Qt.Key.Key_Return)
        changeset = self.store.get(uid)
        self.assertEqual(changeset.status, STATUS_PENDING_APPROVAL)
        self.assertEqual(changeset.assumptions[0].effective_value, "10")
        self.assertTrue(dialog.accept_button.isEnabled())
        dialog.accept_button.setFocus()
        dialog.override_edit(1).setFocus()
        QTest.keyClick(dialog.override_edit(1), QtCore.Qt.Key.Key_Return)
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        self.assertEqual(self.finished, [])

    def test_out_of_range_overrides_are_refused(self):
        self.assertFalse(valid_override(SUBJECT_TOP_ELEVATION, "1e300"))
        self.assertFalse(valid_override(SUBJECT_TOP_ELEVATION, "100000.5"))
        self.assertTrue(valid_override(SUBJECT_TOP_ELEVATION, "-100000"))
        self.assertFalse(valid_override(SUBJECT_THICKNESS, "120.5"))
        self.assertTrue(valid_override(SUBJECT_THICKNESS, "120"))

    def test_ai_text_is_shown_without_controls_and_capped(self):
        reason = "\u202eevil\u2066" + "r" * 2000
        assumption = ChangesetAssumption(
            "a1", SUBJECT_OTHER, "c1", "8\x1b[31m", reason, "S\u200f-101", IMPACT_NORMAL
        )
        changeset = replace(
            _changeset((assumption,)), summary="Add\u202e 1 slab" + "s" * 2000
        )
        _uid, dialog = self.requested(changeset)
        shown = [dialog.summary_label.text()] + [
            dialog.assumption_table.item(0, column).text() for column in (2, 3, 4)
        ]
        for text in shown:
            for character in ("\u202e", "\u2066", "\u200f", "\x1b"):
                self.assertNotIn(character, text)
            self.assertLessEqual(len(text), 500)
        self.assertTrue(dialog.summary_label.text().startswith("Add 1 slab"))


class RaisingApplier:
    def apply(self, changeset, done):
        raise _queue_refused_the_write()


class ApplyExceptionTests(ApprovalTestCase):
    def test_an_exception_while_applying_never_leaves_the_changeset_applying(self):
        self.controller.cleanup()
        self.controller = AiChangesetApprovalController(
            self.store,
            RaisingApplier(),
            self.preview,
            is_sql=lambda _database_id: False,
        )
        self.addCleanup(self.controller.cleanup)
        self.finished = []
        self.controller.changeset_finished.connect(
            lambda uid, status: self.finished.append((uid, status))
        )
        uid, dialog = self.requested(_changeset())
        with self.assertLogs(
            "ost_visualizer.presentation.services.ai_changeset_approval", "ERROR"
        ):
            dialog.accept_button.click()
        self.assertEqual(self.store.get(uid).status, STATUS_FAILED)
        self.assertEqual(self.finished, [(uid, STATUS_FAILED)])
        self.assertTrue(dialog.error_label.isVisibleTo(dialog))
        self.assertNotIn("queue refused", dialog.error_label.text())


LOGGER = "ost_visualizer.presentation.services.ai_changeset_approval"
APPLIED_OUTCOME = ApplyOutcome(True, AppliedChangeset(takeoff_uids=("T1",)), "")


class DeferredApplier:
    def __init__(self):
        self.pending = []

    def apply(self, changeset, done):
        self.pending.append((changeset, done))

    def complete(self, outcome):
        _changeset, done = self.pending.pop(0)
        done(outcome)


class CompletingThenRaisingApplier:
    def apply(self, changeset, done):
        done(APPLIED_OUTCOME)
        raise _raised_after_reporting()


class AsyncApplyTests(ApprovalTestCase):
    def setUp(self):
        super().setUp()
        self.rebuild(applier=DeferredApplier())
        self.errors = self.slot_errors()

    def test_a_second_accept_while_applying_is_refused(self):
        uid, dialog = self.requested(_changeset())
        dialog.accept_button.click()
        dialog.accept_button.click()
        self.assertEqual(len(self.applier.pending), 1)
        self.assertEqual(self.store.get(uid).status, STATUS_APPLYING)
        self.assertIn("being applied", dialog.error_label.text())
        self.assertTrue(dialog.error_label.isVisibleTo(dialog))
        self.assertEqual(self.finished, [])
        self.applier.complete(APPLIED_OUTCOME)
        self.assertEqual(self.store.get(uid).status, STATUS_APPLIED)
        self.assertEqual(self.finished, [(uid, STATUS_APPLIED)])
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(self.controller.dialog_for(uid))
        self.assertEqual(self.errors, [])

    def test_closing_the_review_while_applying_still_records_success(self):
        uid, dialog = self.requested(_changeset())
        dialog.accept_button.click()
        dialog.close()
        self.assertIsNone(self.controller.dialog_for(uid))
        self.assertEqual(self.store.get(uid).status, STATUS_APPLYING)
        self.applier.complete(APPLIED_OUTCOME)
        self.assertEqual(self.store.get(uid).status, STATUS_APPLIED)
        self.assertEqual(self.finished, [(uid, STATUS_APPLIED)])
        self.assertIsNone(self.preview.current)
        self.assertEqual(self.errors, [])

    def test_closing_the_review_while_applying_still_records_a_failure(self):
        uid, dialog = self.requested(_changeset())
        dialog.accept_button.click()
        dialog.close()
        self.applier.complete(ApplyOutcome(False, None, "The bid is locked."))
        self.assertEqual(self.store.get(uid).status, STATUS_FAILED)
        self.assertEqual(self.finished, [(uid, STATUS_FAILED)])
        self.assertEqual(self.controller.last_error(uid), "The bid is locked.")
        self.assertEqual(dialog.error_label.text(), "")
        self.assertEqual(self.errors, [])

    def test_a_failure_keeps_its_code_for_the_ai_and_its_text_for_the_user(self):
        for closed in (False, True):
            with self.subTest(closed=closed):
                uid, dialog = self.requested(_changeset())
                dialog.accept_button.click()
                if closed:
                    dialog.close()
                self.applier.complete(
                    ApplyOutcome(
                        False,
                        None,
                        "Only for the user.",
                        "condition_folders_unreadable",
                    )
                )
                failed = self.store.get(uid)
                self.assertEqual(failed.failure_code, "condition_folders_unreadable")
                self.assertNotIn("Only for the user.", repr(failed))
                self.assertEqual(self.controller.last_error(uid), "Only for the user.")

    def test_a_completion_arriving_after_cleanup_is_still_recorded(self):
        uid, dialog = self.requested(_changeset())
        dialog.accept_button.click()
        self.controller.cleanup()
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(self.controller.dialog_for(uid))
        self.applier.complete(APPLIED_OUTCOME)
        self.assertEqual(self.store.get(uid).status, STATUS_APPLIED)
        self.assertEqual(self.finished, [(uid, STATUS_APPLIED)])
        self.assertIsNone(self.preview.current)
        self.assertEqual(self.errors, [])


class ControllerEdgeTests(ApprovalTestCase):
    def test_approving_after_expiry_is_refused(self):
        now = [100.0]
        self.rebuild(store=AiChangesetStore(clock=lambda: now[0]))
        uid, dialog = self.requested(_changeset())
        now[0] += CHANGESET_EXPIRY_SECONDS
        dialog.accept_button.click()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_EXPIRED)
        self.assertIn("expired", dialog.error_label.text())
        self.assertIn("expired", self.controller.last_error(uid))
        self.assertEqual(self.finished, [])

    def test_switching_bids_between_request_and_accept_makes_it_stale(self):
        bid = [SimpleNamespace(file_path="C:/jobs/a.mdb", bid_uid="7")]
        project = SimpleNamespace(
            get_current_bid_ref=lambda: bid[0],
            get_page=lambda uid: Page(uid=uid, name="P"),
        )
        self.rebuild(
            store=AiChangesetStore(
                clock=lambda: 100.0, token_reader=ProjectDataTokenReader(project)
            )
        )
        uid, dialog = self.requested(_changeset())
        bid[0] = SimpleNamespace(file_path="C:/jobs/a.mdb", bid_uid="8")
        dialog.accept_button.click()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_STALE)
        self.assertIn("changed", dialog.error_label.text())
        self.assertEqual(self.finished, [])

    def test_an_unknown_request_is_ignored_and_logged(self):
        with self.assertLogs(LOGGER, "INFO") as logs:
            self.controller.on_apply_requested("missing")
        self.assertIn(ERROR_CHANGESET_NOT_FOUND, logs.output[0])
        self.assertIsNone(self.controller.dialog_for("missing"))
        self.assertEqual(self.preview.shown, [])

    def test_unknown_changesets_without_a_review_record_the_error(self):
        self.controller.reject("missing")
        self.assertEqual(
            self.controller.last_error("missing"),
            AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
        )
        self.controller.accept("missing")
        self.assertEqual(
            self.controller.last_error("missing"),
            AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
        )
        self.assertEqual(self.finished, [])

    def test_rejecting_without_a_review_clears_the_ghost(self):
        added = self.proposals.add(_changeset())
        self.proposals.request_apply(added.uid)
        self.preview.show(added)
        self.controller.reject(added.uid)
        self.assertEqual(self.store.get(added.uid).status, STATUS_REJECTED)
        self.assertEqual(self.finished, [(added.uid, STATUS_REJECTED)])
        self.assertIsNone(self.preview.current)

    def test_rejecting_a_hidden_review_forgets_it(self):
        uid, dialog = self.requested(_changeset())
        dialog.hide()
        self.controller.reject(uid)
        self.assertIsNone(self.controller.dialog_for(uid))
        self.assertEqual(self.store.get(uid).status, STATUS_REJECTED)

    def test_rejecting_closes_the_review_at_once(self):
        uid, dialog = self.requested(_changeset())
        self.assertTrue(dialog.isVisible())
        dialog.reject_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(self.controller.dialog_for(uid))

    def test_a_refused_reject_is_reported_without_refreshing_the_review(self):
        assumption = ChangesetAssumption(
            "a1", SUBJECT_OTHER, "c1", "flat", "r", "S-101", IMPACT_NORMAL
        )
        uid, dialog = self.requested(_changeset((assumption,)))
        self.proposals.revise_assumption(uid, "a1", "sloped", "r")
        self.proposals.discard(uid)
        with self.assertLogs(
            "ost_visualizer.presentation.services.ai_changeset_approval", "WARNING"
        ) as logs:
            dialog.reject_button.click()
        message = "The changeset was discarded and cannot do that."
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [f"{dialog.windowTitle()}: {message}"],
        )
        self.assertEqual(dialog.error_label.text(), message)
        self.assertTrue(dialog.error_label.isVisibleTo(dialog))
        self.assertEqual(self.controller.last_error(uid), message)
        self.assertEqual(dialog.assumption_table.item(0, 2).text(), "flat")
        self.assertIs(self.controller.dialog_for(uid), dialog)
        self.assertEqual(self.finished, [])

    def test_a_success_without_a_record_is_treated_as_a_failure(self):
        self.applier.outcome = ApplyOutcome(True, None)
        uid, dialog = self.requested(_changeset())
        dialog.accept_button.click()
        message = "The changeset could not be applied."
        self.assertEqual(self.store.get(uid).status, STATUS_FAILED)
        self.assertEqual(self.finished, [(uid, STATUS_FAILED)])
        self.assertEqual(self.controller.last_error(uid), message)
        self.assertEqual(dialog.error_label.text(), message)

    def test_an_applier_that_raises_after_reporting_keeps_its_outcome(self):
        self.rebuild(applier=CompletingThenRaisingApplier())
        uid, _dialog = self.requested(_changeset())
        with self.assertLogs(LOGGER, "ERROR"):
            self.controller.accept(uid)
        self.assertEqual(self.store.get(uid).status, STATUS_APPLIED)
        self.assertEqual(self.finished, [(uid, STATUS_APPLIED)])

    def test_assumption_clicks_from_a_forgotten_review_raise_nothing(self):
        errors = self.slot_errors()
        assumption = ChangesetAssumption(
            "a1", SUBJECT_OTHER, "c1", "flat", "r", "S-101", IMPACT_NORMAL
        )
        uid, dialog = self.requested(_changeset((assumption,)))
        dialog.close()
        dialog.accept_assumption_button(0).click()
        dialog.override_edit(0).setText("5")
        dialog.override_button(0).click()
        self.assertEqual(errors, [])
        self.assertIsNone(self.controller.dialog_for(uid))

    def test_apply_outcomes_are_immutable(self):
        outcome = ApplyOutcome(False, None, APPLY_RAISED_MESSAGE, "apply_failed")
        with self.assertRaises(FrozenInstanceError):
            outcome.success = True


def _scale_changeset(
    scale=ProposedScale("page-1", 0.25, 48.0, 1.0, 96.0), assumptions=()
):
    return AiChangeset(
        uid="cs",
        database_id="d",
        bid_uid="7",
        bid_key="a" * 32,
        kind=KIND_SCALE,
        created_at=0.0,
        scale=scale,
        assumptions=assumptions,
    )


def _assumption(uid, subject, impact=IMPACT_HIGH):
    return ChangesetAssumption(uid, subject, "c1", "8", "r", "S-101", impact)


class ReviewDialogWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def dialog(self, changeset, is_sql=False):
        dialog = AiChangesetReviewDialog(changeset, is_sql)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def elements(self, assumptions=()):
        return replace(_changeset(assumptions), uid="cs", summary="")

    def test_the_window_is_a_titled_modeless_dialog_kept_after_close(self):
        dialog = self.dialog(self.elements())
        self.assertEqual(dialog.windowTitle(), REVIEW_DIALOG_TITLE)
        self.assertFalse(dialog.isModal())
        self.assertFalse(
            dialog.testAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        )
        self.assertEqual(dialog.changeset_uid, "cs")
        self.assertFalse(dialog.error_label.isVisibleTo(dialog))
        self.assertEqual(dialog.error_label.text(), "")

    def test_the_layout_stacks_text_tables_notes_and_buttons(self):
        dialog = self.dialog(self.elements())
        layout = dialog.layout()
        self.assertEqual(layout.count(), 10)
        intro = layout.itemAt(0).widget()
        self.assertTrue(intro.text().startswith("An AI client asked"))
        expected = (
            dialog.summary_label,
            dialog.quantity_table,
            dialog.outline_area,
            dialog.outline_count_label,
            dialog.assumption_table,
            dialog.sql_note_label,
            dialog.checking_label,
            dialog.error_label,
        )
        for index, widget in enumerate(expected, start=1):
            self.assertIs(layout.itemAt(index).widget(), widget)
        buttons = layout.itemAt(9).layout()
        self.assertEqual(buttons.count(), 3)
        self.assertIsNotNone(buttons.itemAt(0).spacerItem())
        self.assertEqual(buttons.stretch(0), 1)
        self.assertIs(buttons.itemAt(1).widget(), dialog.reject_button)
        self.assertIs(buttons.itemAt(2).widget(), dialog.accept_button)
        for label in (intro, dialog.summary_label, dialog.sql_note_label):
            self.assertEqual(label.textFormat(), QtCore.Qt.TextFormat.PlainText)
            self.assertEqual(
                label.textInteractionFlags(),
                QtCore.Qt.TextInteractionFlag.TextSelectableByMouse,
            )
            self.assertTrue(label.wordWrap())
            self.assertFalse(label.openExternalLinks())

    def test_tables_have_headers_and_read_only_items(self):
        dialog = self.dialog(self.elements((_assumption("a1", SUBJECT_OTHER),)))
        for table, columns in (
            (
                dialog.quantity_table,
                ["Condition", "Takeoffs", "Area (SF)", "Volume (CY)"],
            ),
            (
                dialog.assumption_table,
                ["Subject", "Impact", "Proposed", "Reason", "Sheet", "Status", ""],
            ),
        ):
            self.assertEqual(
                [
                    table.horizontalHeaderItem(c).text()
                    for c in range(table.columnCount())
                ],
                columns,
            )
            self.assertTrue(table.verticalHeader().isHidden())
            self.assertEqual(table.rowCount(), 1)
            for column in range(
                table.columnCount() - (table is dialog.assumption_table)
            ):
                flags = table.item(0, column).flags()
                self.assertFalse(flags & QtCore.Qt.ItemFlag.ItemIsEditable)
        self.assertEqual(dialog.assumption_table.item(0, 5).text(), "open")

    def test_assumption_rows_carry_their_own_action_widgets(self):
        dialog = self.dialog(self.elements((_assumption("a1", SUBJECT_OTHER),)))
        actions = dialog.assumption_table.cellWidget(0, 6)
        self.assertIs(dialog.accept_assumption_button(0).parentWidget(), actions)
        layout = actions.layout()
        self.assertEqual(layout.contentsMargins(), QtCore.QMargins(0, 0, 0, 0))
        self.assertEqual(
            [layout.itemAt(index).widget() for index in range(layout.count())],
            [
                dialog.accept_assumption_button(0),
                dialog.override_edit(0),
                dialog.override_button(0),
            ],
        )
        self.assertEqual(
            dialog.override_edit(0).placeholderText(),
            AI_CHANGESET_REVIEW_DIALOG_PLACEHOLDER_VALUE,
        )
        for button in (
            dialog.reject_button,
            dialog.accept_button,
            dialog.accept_assumption_button(0),
            dialog.override_button(0),
        ):
            self.assertFalse(button.isDefault())
            self.assertFalse(button.autoDefault())

    def shown_with_every_kind_of_assumption(self):
        dialog = self.dialog(
            self.elements(
                tuple(
                    replace(
                        _assumption(f"a{index}", subject),
                        value="96.00 in",
                        reason="The outline was closed across a gap. " * 4,
                    )
                    for index, subject in enumerate(
                        (SUBJECT_THICKNESS, SUBJECT_CLOSING_SEGMENT, SUBJECT_SCALE)
                    )
                )
            )
        )
        dialog.show()
        self.addCleanup(dialog.hide)
        self.app.processEvents()
        return dialog

    def assert_row_widgets_fit(self, dialog):
        table = dialog.assumption_table
        for row in range(table.rowCount()):
            for name, widget in (
                ("accept", dialog.accept_assumption_button(row)),
                ("edit", dialog.override_edit(row)),
                ("override", dialog.override_button(row)),
            ):
                with self.subTest(row=row, widget=name):
                    self.assertGreaterEqual(widget.width(), widget.sizeHint().width())
                    self.assertGreaterEqual(widget.height(), widget.sizeHint().height())

    def test_the_assumption_buttons_are_whole_when_the_review_opens(self):
        screen = mock.Mock()
        screen.availableGeometry.return_value = QtCore.QRect(0, 0, 2560, 1440)
        with mock.patch.object(AiChangesetReviewDialog, "screen", return_value=screen):
            dialog = self.shown_with_every_kind_of_assumption()
        self.assert_row_widgets_fit(dialog)
        viewport = dialog.assumption_table.viewport()
        for row in range(3):
            button = dialog.override_button(row)
            corner = button.mapTo(viewport, button.rect().bottomRight())
            self.assertTrue(viewport.rect().contains(corner))
        table = dialog.assumption_table
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        widths = [table.columnWidth(column) for column in range(table.columnCount())]
        dialog.resize(dialog.width() + 200, dialog.height())
        self.app.processEvents()
        widths[3] += 200
        self.assertEqual(
            [table.columnWidth(column) for column in range(table.columnCount())], widths
        )

    def test_the_review_never_opens_wider_than_the_screen(self):
        screen = mock.Mock()
        screen.availableGeometry.return_value = QtCore.QRect(0, 0, 500, 400)
        with mock.patch.object(AiChangesetReviewDialog, "screen", return_value=screen):
            dialog = self.shown_with_every_kind_of_assumption()
        self.assertEqual(dialog.width(), 500)
        self.assert_row_widgets_fit(dialog)

    def test_the_assumption_buttons_stay_whole_in_a_narrow_review(self):
        dialog = self.shown_with_every_kind_of_assumption()
        dialog.resize(300, 500)
        self.app.processEvents()
        self.assert_row_widgets_fit(dialog)

    def test_the_assumption_buttons_fit_longer_texts_and_a_larger_font(self):
        module = "ost_visualizer.presentation.dialogs.ai_changeset_review_dialog."
        font = self.app.font()
        self.addCleanup(self.app.setFont, font)
        larger = QtGui.QFont(font)
        larger.setPointSize(24)
        self.app.setFont(larger)
        with (
            mock.patch(
                module + "AI_CHANGESET_REVIEW_DIALOG_LABEL_ACCEPT", "Accept this value"
            ),
            mock.patch(
                module + "AI_CHANGESET_REVIEW_DIALOG_LABEL_OVERRIDE",
                "Override with another value",
            ),
        ):
            dialog = self.shown_with_every_kind_of_assumption()
        self.assertGreater(dialog.override_button(0).sizeHint().height(), 30)
        self.assert_row_widgets_fit(dialog)

    def test_scale_assumptions_can_only_be_accepted(self):
        dialog = self.dialog(
            _scale_changeset(
                assumptions=(
                    _assumption("a1", SUBJECT_SCALE),
                    _assumption("a2", SUBJECT_OTHER, IMPACT_NORMAL),
                )
            )
        )
        self.assertFalse(dialog.override_edit(0).isEnabled())
        self.assertFalse(dialog.override_button(0).isEnabled())
        self.assertTrue(dialog.accept_assumption_button(0).isEnabled())
        self.assertTrue(dialog.override_edit(1).isEnabled())
        self.assertTrue(dialog.override_button(1).isEnabled())

    def test_default_summaries_describe_the_change(self):
        cases = (
            (_scale_changeset(), "Set the page scale to 0.25 : 48 (was 1 : 96)."),
            (_scale_changeset(scale=None), "Add 0 takeoffs in 0 new conditions."),
            (
                replace(
                    self.elements(), scale=ProposedScale("page-1", 1.0, 2.0, 3.0, 4.0)
                ),
                "Add 1 takeoff in 1 new condition.",
            ),
        )
        for changeset, summary in cases:
            with self.subTest(summary=summary):
                self.assertEqual(self.dialog(changeset).summary_label.text(), summary)

    def test_tables_without_rows_are_hidden_until_rows_arrive(self):
        dialog = self.dialog(_scale_changeset())
        self.assertTrue(dialog.quantity_table.isHidden())
        self.assertTrue(dialog.assumption_table.isHidden())
        dialog.refresh(self.elements((_assumption("a1", SUBJECT_OTHER),)))
        self.assertFalse(dialog.quantity_table.isHidden())
        self.assertFalse(dialog.assumption_table.isHidden())

    def test_invalid_overrides_name_the_expected_unit_and_valid_ones_clear_it(self):
        dialog = self.dialog(
            self.elements(
                (
                    _assumption("a1", SUBJECT_THICKNESS),
                    _assumption("a2", SUBJECT_TOP_ELEVATION),
                    _assumption("a3", SUBJECT_OTHER, IMPACT_NORMAL),
                )
            )
        )
        overridden = []
        dialog.assumption_overridden.connect(
            lambda uid, value: overridden.append((uid, value))
        )
        for row, expected in (
            (0, AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_VALUE_IN_INCHES),
            (1, AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_VALUE_IN_INCHES),
            (2, AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_NUMBER),
        ):
            with self.subTest(row=row):
                dialog.override_edit(row).setText("abc")
                dialog.override_button(row).click()
                self.assertEqual(dialog.error_label.text(), expected)
                self.assertTrue(dialog.error_label.isVisibleTo(dialog))
                dialog.override_edit(row).setText(" 5 ")
                dialog.override_button(row).click()
                self.assertFalse(dialog.error_label.isVisibleTo(dialog))
        self.assertEqual(overridden, [("a1", "5"), ("a2", "5"), ("a3", "5")])

    def test_override_bounds_per_subject(self):
        cases = (
            (SUBJECT_THICKNESS, "0", False),
            (SUBJECT_THICKNESS, "0.5", True),
            (SUBJECT_THICKNESS, "inf", False),
            (SUBJECT_TOP_ELEVATION, "100000", True),
            (SUBJECT_TOP_ELEVATION, "nan", False),
            (SUBJECT_OTHER, "inf", False),
            (SUBJECT_OTHER, "abc", False),
            (SUBJECT_OTHER, "0", False),
            (SUBJECT_OTHER, "0.5", True),
            (SUBJECT_OTHER, "200", True),
            (SUBJECT_SCALE, "-1", False),
        )
        for subject, text, expected in cases:
            with self.subTest(subject=subject, text=text):
                self.assertIs(valid_override(subject, text), expected)


def _regions(*checked, assumptions=(), polygon=SQUARE):
    takeoffs = tuple(
        ProposedTakeoff(f"t{index}", "page-1", "c1", polygon, gaps_checked=item)
        for index, item in enumerate(checked, start=1)
    )
    return replace(_changeset(assumptions), takeoffs=takeoffs)


class RegionWithoutGapCheckTests(ApprovalTestCase):
    def assert_not_applied(self, uid, dialog):
        self.assertFalse(dialog.accept_button.isEnabled())
        dialog.accept_button.click()
        self.controller.accept(uid)
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)

    @staticmethod
    def ticks(dialog):
        return [box.isChecked() for box in dialog.outline_checkboxes]

    def test_no_gap_check_blocks(self):
        uid, dialog = self.requested(_regions(False))
        self.assert_not_applied(uid, dialog)
        self.assertEqual(
            self.controller.last_error(uid),
            AI_CHANGESET_STORE_MESSAGE_CONFIRM_EVERY_OUTLINE_THAT_WAS_NOT_CHECKED,
        )

    def test_the_confirmation_enables_only_that_region(self):
        uid, dialog = self.requested(_regions(False, True, False))
        first, second = dialog.outline_checkboxes
        first.click()
        self.assertEqual(self.ticks(dialog), [True, False])
        self.assertFalse(dialog.accept_button.isEnabled())
        second.click()
        self.assertTrue(dialog.accept_button.isEnabled())
        first.click()
        self.assert_not_applied(uid, dialog)
        for box in dialog.outline_checkboxes:
            box.setChecked(True)
        dialog.accept_button.click()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])

    def test_a_region_with_a_gap_check_never_asks(self):
        _uid, dialog = self.requested(_regions(True, True))
        self.assertEqual(dialog.outline_checkboxes, [])
        self.assertTrue(dialog.outline_area.isHidden())
        self.assertTrue(dialog.outline_count_label.isHidden())
        dialog.accept_button.click()
        self.assertEqual(len(self.applier.calls), 1)

    def test_the_confirmation_is_cleared_when_the_region_changes(self):
        first, dialog = self.requested(_regions(False))
        dialog.outline_checkboxes[0].click()
        moved = tuple(value + 1.0 for value in SQUARE)
        second, other = self.requested(_regions(False, polygon=moved))
        self.assertEqual((self.ticks(dialog), self.ticks(other)), ([True], [False]))
        self.assert_not_applied(second, other)
        again, same = self.requested(_regions(False))
        self.assertEqual(self.ticks(same), [False])
        self.assert_not_applied(again, same)
        self.assertTrue(dialog.accept_button.isEnabled())
        dialog.refresh(replace(self.store.get(first), revision=1))
        self.assertEqual(self.ticks(dialog), [False])

    def test_the_block_texts_come_from_the_texts_files(self):
        _uid, dialog = self.requested(_regions(True, False, False))
        self.assertEqual(
            [label.text() for label in dialog.outline_labels],
            [
                AI_CHANGESET_REVIEW_DIALOG_LABEL_OUTLINE_NOT_CHECKED_FOR_GAPS.format(
                    region_number=number,
                    condition_name="Slab 8in @T 100' - 0\"",
                    area_sf=1200.0,
                )
                for number in (2, 3)
            ],
        )
        for number, box, label in zip(
            (2, 3), dialog.outline_checkboxes, dialog.outline_labels, strict=True
        ):
            self.assertEqual(
                box.text(),
                AI_CHANGESET_REVIEW_DIALOG_LABEL_I_CHECKED_THIS_OUTLINE.format(
                    region_number=number
                ),
            )
            self.assertEqual(box.accessibleName(), box.text())
            self.assertEqual(box.accessibleDescription(), label.text())
            rows = dialog.outline_area.widget().layout()
            self.assertEqual(rows.indexOf(label) + 1, rows.indexOf(box))
            self.assertGreater(rows.indexOf(box), 0)
        dialog.refresh(self.store.get(dialog.changeset_uid))
        self.assertEqual(len(dialog.outline_labels), 2)

    def test_the_count_follows_every_tick(self):
        _uid, dialog = self.requested(_regions(False, False, False))
        first, second, third = dialog.outline_checkboxes
        plural = AI_CHANGESET_REVIEW_DIALOG_LABEL_REGIONS_NEED_CONFIRMATION
        one = AI_CHANGESET_REVIEW_DIALOG_LABEL_ONE_REGION_NEEDS_CONFIRMATION
        for box, text in (
            (None, plural.format(region_count=3)),
            (first, plural.format(region_count=2)),
            (second, one),
            (third, None),
            (second, one),
            (first, plural.format(region_count=2)),
        ):
            if box is not None:
                box.click()
            with self.subTest(text=text):
                self.assertEqual(dialog.outline_count_label.isHidden(), text is None)
                self.assertEqual(dialog.accept_button.isEnabled(), text is None)
                if text is not None:
                    self.assertEqual(dialog.outline_count_label.text(), text)

    def test_the_users_own_answers_keep_a_tick_and_ai_changes_clear_it(self):
        assumptions = tuple(
            ChangesetAssumption(uid, SUBJECT_THICKNESS, "c1", "8", "r", "", IMPACT_HIGH)
            for uid in ("a1", "a2")
        )
        uid, dialog = self.requested(_regions(False, assumptions=assumptions))
        dialog.outline_checkboxes[0].click()
        self.assertFalse(dialog.accept_button.isEnabled())
        dialog.accept_assumption_button(0).click()
        self.assertEqual(self.ticks(dialog), [True])
        self.assertFalse(dialog.accept_button.isEnabled())
        dialog.override_edit(1).setText("9")
        dialog.override_button(1).click()
        self.assertEqual(self.ticks(dialog), [True])
        self.assertTrue(dialog.accept_button.isEnabled())
        self.controller.on_apply_requested(uid)
        self.assertEqual(self.ticks(dialog), [True])
        for change in (
            lambda: self.proposals.add_assumption(
                uid, SUBJECT_OTHER, "c1", "v", "r", ""
            ),
            lambda: self.proposals.revise_assumption(uid, "a3", "w", "r"),
        ):
            change()
            dialog.accept_button.click()
            self.assertEqual(self.applier.calls, [])
            self.assertEqual(self.ticks(dialog), [False])
            self.assertFalse(dialog.accept_button.isEnabled())
            dialog.outline_checkboxes[0].click()
        self.proposals.revise_assumption(uid, "a3", "x", "r")
        self.controller.on_apply_requested(uid)
        self.assertEqual(self.ticks(dialog), [False])

    def test_reopening_the_review_clears_a_tick(self):
        uid, dialog = self.requested(_regions(False))
        dialog.outline_checkboxes[0].click()
        dialog.close()
        self.controller.accept(uid)
        self.assertEqual(self.applier.calls, [])
        self.controller.on_apply_requested(uid)
        reopened = self.controller.dialog_for(uid)
        self.assertIsNot(reopened, dialog)
        self.assertEqual(self.ticks(reopened), [False])
        self.assert_not_applied(uid, reopened)

    def test_a_drawing_that_cannot_be_read_keeps_the_region_blocked(self):
        drawing = {"page:page-1": "page", "page_drawing:page-1": "first"}
        self.rebuild(
            store=AiChangesetStore(
                clock=lambda: 100.0,
                token_reader=lambda _database_id, _bid_uid, resources: {
                    resource: drawing[resource] for resource in resources
                },
            )
        )
        uid, dialog = self.requested(_regions(False))
        dialog.outline_checkboxes[0].click()
        drawing["page_drawing:page-1"] = "missing"
        dialog.accept_button.click()
        self.assertEqual(
            dialog.error_label.text(),
            AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
        )
        self.assertFalse(dialog.outline_area.isHidden())
        self.assertEqual(self.ticks(dialog), [False])
        self.assert_not_applied(uid, dialog)

    def test_the_checkbox_works_by_keyboard_and_a_long_list_scrolls(self):
        uid, dialog = self.requested(_regions(*[False] * 40))
        self.assertLess(
            dialog.outline_area.height(), dialog.outline_area.widget().height()
        )
        self.assertEqual(dialog.outline_area.height(), 120)
        self.assertTrue(dialog.outline_area.widgetResizable())
        bar = dialog.outline_area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        dialog.activateWindow()
        dialog.outline_checkboxes[0].setFocus()
        for box in dialog.outline_checkboxes:
            self.assertIs(dialog.focusWidget(), box)
            QTest.keyClick(box, QtCore.Qt.Key.Key_Space)
            self.assertTrue(box.isChecked())
            if box is not dialog.outline_checkboxes[-1]:
                QTest.keyClick(box, QtCore.Qt.Key.Key_Tab)
        self.assertGreater(bar.value(), 0)
        self.assertTrue(dialog.accept_button.isEnabled())
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)


class ReplacedDrawingTests(ApprovalTestCase):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.drawing = Path(directory.name) / "a.pdf"
        self.overlay = Path(directory.name) / "overlay.pdf"
        self.drawing.write_bytes(b"first drawing")
        self.overlay.write_bytes(b"first overlay")
        self.pages = {
            f"page-{index}": Page(
                uid=f"page-{index}",
                name="P",
                image_path=str(self.drawing),
                page_index=index - 1,
                overlay_image_path=str(self.overlay),
            )
            for index in (1, 2)
        }
        bid = SimpleNamespace(file_path="C:/jobs/a.mdb", bid_uid="7")
        project = SimpleNamespace(
            get_current_bid_ref=lambda: bid, get_page=self.pages.get
        )
        self.rebuild(
            store=AiChangesetStore(
                clock=lambda: 100.0, token_reader=ProjectDataTokenReader(project)
            )
        )

    def touch(self, path):
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))

    def assert_run_again(self, uid, dialog):
        for box in dialog.outline_checkboxes:
            box.setChecked(True)
        for _attempt in range(2):
            self.controller.accept(uid)
            self.assertEqual(
                dialog.error_label.text(),
                AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_CHANGED_AFTER_THE,
            )
            self.assertTrue(dialog.error_label.isVisible())
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.finished, [])
        self.assertEqual(self.store.get(uid).status, STATUS_STALE)

    def test_a_drawing_replaced_while_the_review_is_open_blocks_accept(self):
        for checked in (True, False):
            with self.subTest(checked=checked):
                uid, dialog = self.requested(_regions(checked))
                self.drawing.write_bytes(b"another drawing" * (2 + checked))
                self.assert_run_again(uid, dialog)

    def test_a_drawing_that_was_only_touched_counts_as_replaced(self):
        uid, dialog = self.requested(_regions(True))
        self.touch(self.drawing)
        self.assert_run_again(uid, dialog)

    def test_a_region_on_a_later_page_of_the_file_counts_too(self):
        (takeoff,) = _regions(True).takeoffs
        uid, dialog = self.requested(
            replace(_regions(True), takeoffs=(replace(takeoff, page_uid="page-2"),))
        )
        self.drawing.write_bytes(b"another drawing")
        self.assert_run_again(uid, dialog)

    def test_a_replaced_overlay_drawing_does_not_block(self):
        uid, dialog = self.requested(_regions(True))
        self.overlay.write_bytes(b"another overlay")
        dialog.accept_button.click()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])

    def test_a_checked_region_waits_for_a_drawing_that_cannot_be_read(self):
        uid, dialog = self.requested(_regions(True))
        away = self.drawing.with_name("away.pdf")
        self.drawing.rename(away)
        dialog.accept_button.click()
        self.assertEqual(
            dialog.error_label.text(),
            AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
        )
        self.assertEqual(self.applier.calls, [])
        away.rename(self.drawing)
        dialog.accept_button.click()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])

    def test_a_page_without_a_drawing_can_be_accepted(self):
        self.pages["page-1"] = replace(self.pages["page-1"], image_path=None)
        uid, dialog = self.requested(_regions(True))
        dialog.accept_button.click()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])


class DrawingCheckTests(ApprovalTestCase):
    def setUp(self):
        super().setUp()
        self.bid = [SimpleNamespace(file_path="C:/jobs/a.mdb", bid_uid="7")]
        self.values = {}
        self.release = threading.Event()
        self.release.set()
        self.addCleanup(self.release.set)
        self.readers = []
        self.failure = None
        self.planned = []
        self.plan_failure = None
        self.rebuild(
            store=AiChangesetStore(clock=lambda: 100.0, token_reader=self.read)
        )
        self.controller.cleanup()
        self.check = self.new_check(self.plan)
        self.controller = AiChangesetApprovalController(
            self.store,
            self.applier,
            self.preview,
            is_sql=lambda _database_id: False,
            check_drawings=self.check,
        )
        self.addCleanup(self.join_checks)
        self.addCleanup(self.controller.cleanup)
        self.controller.changeset_finished.connect(
            lambda uid, status: self.finished.append((uid, status))
        )

    def new_check(self, plan):
        return DrawingCheck(self.store.get, plan)

    def read(self, _database_id, _bid_uid, resources):
        if self.bid[0] is None:
            return dict.fromkeys(resources, "closed")
        return {name: self.values.get(name, "first") for name in resources}

    def plan(self, database_id, bid_uid, resources):
        self.planned.append((database_id, bid_uid, tuple(resources)))
        if self.plan_failure is not None:
            raise self.plan_failure
        return partial(self.look_up, tuple(resources))

    def look_up(self, resources):
        self.readers.append(threading.current_thread())
        self.release.wait(20.0)
        if self.failure is not None:
            raise self.failure
        return {name: self.values.get(name, "first") for name in resources}

    def join_checks(self):
        self.release.set()
        for thread in self.readers:
            thread.join(10.0)
        self.app.processEvents()

    def wait_for(self, condition):
        deadline = time.monotonic() + 10.0
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertTrue(condition())

    def waiting(self, changeset=None):
        uid, dialog = self.requested(changeset or _regions(True))
        self.release.clear()
        dialog.accept_button.click()
        self.wait_for(lambda: self.readers)
        return uid, dialog

    def finish(self):
        self.join_checks()
        self.app.processEvents()

    def test_accept_does_not_wait_for_a_drawing_that_does_not_answer(self):
        uid, dialog = self.requested(_regions(True))
        self.release.clear()
        started = time.monotonic()
        dialog.accept_button.click()
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        self.release.set()
        self.wait_for(lambda: self.applier.calls)
        self.assertEqual([item.uid for item in self.applier.calls], [uid])
        self.assertIsNot(self.readers[0], threading.current_thread())
        self.assertTrue(self.readers[0].daemon)
        self.assertEqual(self.finished, [(uid, STATUS_APPLIED)])

    def test_a_second_accept_while_waiting_does_nothing(self):
        uid, dialog = self.waiting()
        self.assertFalse(dialog.accept_button.isEnabled())
        dialog.accept_button.click()
        self.controller.accept(uid)
        self.controller.on_apply_requested(uid)
        self.assertFalse(dialog.accept_button.isEnabled())
        self.finish()
        self.assertEqual(len(self.readers), 1)
        self.assertEqual([item.uid for item in self.applier.calls], [uid])
        self.assertEqual(self.errors_shown(dialog), "")

    def test_the_window_says_that_it_checks_the_drawing_only_while_it_does(self):
        text = "Checking the drawing file..."
        _uid, dialog = self.requested(_regions(True))

        def shown():
            return [
                label.text()
                for label in dialog.findChildren(QtWidgets.QLabel)
                if label.text() == text and label.isVisible()
            ]

        self.assertEqual(shown(), [])
        self.values["page_drawing:page-1"] = "missing"
        self.release.clear()
        dialog.accept_button.click()
        self.assertEqual(shown(), [text])
        self.finish()
        self.assertEqual(shown(), [])
        self.assertTrue(dialog.accept_button.isEnabled())

    @staticmethod
    def errors_shown(dialog):
        return dialog.error_label.text() if isValid(dialog) else ""

    def test_nothing_can_be_changed_while_waiting_and_everything_after_a_refusal(self):
        assumption = _assumption("a1", SUBJECT_THICKNESS, IMPACT_NORMAL)
        uid, dialog = self.requested(_regions(False, assumptions=(assumption,)))
        dialog.outline_checkboxes[0].click()
        self.release.clear()
        dialog.accept_button.click()
        controls = (
            dialog.outline_checkboxes[0],
            dialog.accept_assumption_button(0),
            dialog.override_button(0),
        )
        self.assertEqual([item.isEnabled() for item in controls], [False] * 3)
        self.assertTrue(dialog.reject_button.isEnabled())
        self.values["page_drawing:page-1"] = "missing"
        self.finish()
        self.assertEqual(
            dialog.error_label.text(),
            AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
        )
        self.assertEqual(self.applier.calls, [])
        self.assertTrue(dialog.outline_checkboxes[0].isEnabled())
        self.assertTrue(dialog.accept_assumption_button(0).isEnabled())
        self.values.clear()
        dialog.outline_checkboxes[0].click()
        dialog.accept_button.click()
        self.finish()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])

    def test_a_window_closed_while_waiting_applies_nothing(self):
        errors = self.slot_errors()
        uid, dialog = self.waiting()
        dialog.close()
        self.controller.on_apply_requested(uid)
        reopened = self.controller.dialog_for(uid)
        self.assertTrue(reopened.accept_button.isEnabled())
        self.finish()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        reopened.accept_button.click()
        self.finish()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])
        self.assertEqual(errors, [])

    def test_an_accept_in_a_reopened_window_does_not_wait_for_the_old_check(self):
        errors = self.slot_errors()
        uid, dialog = self.waiting()
        dialog.close()
        self.controller.on_apply_requested(uid)
        self.controller.dialog_for(uid).accept_button.click()
        self.wait_for(lambda: self.readers[1:])
        self.finish()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])
        self.assertEqual(errors, [])

    def test_an_accept_without_a_window_is_refused_without_reading_files(self):
        uid, dialog = self.requested(_regions(True))
        dialog.close()
        self.controller.accept(uid)
        self.assertEqual(self.readers, [])
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(
            self.controller.last_error(uid),
            AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
        )

    def test_a_check_that_outlives_the_application_ends_quietly(self):
        uid, _dialog = self.requested(_regions(True))
        check = self.new_check(self.plan)
        received = []
        self.release.clear()
        with mock.patch.object(threading, "excepthook") as raised:
            check(uid, received.append)
            self.wait_for(lambda: self.readers)
            delete(check)
            self.finish()
        raised.assert_not_called()
        self.assertEqual(received, [])

    def test_a_reject_while_waiting_wins(self):
        uid, dialog = self.waiting()
        dialog.reject_button.click()
        self.finish()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.finished, [(uid, STATUS_REJECTED)])

    def test_a_bid_closed_while_waiting_ends_the_proposal(self):
        uid, dialog = self.waiting()
        self.bid[0] = None
        self.finish()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_STALE)
        self.assertIn("changed", dialog.error_label.text())

    def test_a_change_by_the_ai_while_waiting_is_never_accepted_unseen(self):
        for shown_again in (False, True):
            with self.subTest(shown_again=shown_again):
                self.readers.clear()
                uid, dialog = self.waiting()
                self.proposals.add_assumption(uid, SUBJECT_OTHER, "c1", "v", "r", "")
                if shown_again:
                    self.controller.on_apply_requested(uid)
                self.finish()
                self.assertEqual(self.applier.calls, [])
                self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
                self.assertIn("AI changed", dialog.error_label.text())

    def test_a_check_that_fails_blocks_and_is_logged_without_details(self):
        uid, dialog = self.requested(_regions(True))
        self.failure = RuntimeError("secret path")
        with self.assertLogs(LOGGER, "WARNING") as logs:
            dialog.accept_button.click()
            self.finish()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(
            dialog.error_label.text(),
            AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
        )
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("secret", " ".join(logs.output))
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)

    def test_the_project_is_read_only_on_the_calling_thread(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        drawing = Path(directory.name) / "a.pdf"
        drawing.write_bytes(b"%PDF-1.4")
        page = SimpleNamespace(image_path=str(drawing))
        threads = []

        def read(value):
            threads.append(threading.current_thread())
            return value

        reader = ProjectDataTokenReader(
            SimpleNamespace(
                get_current_bid_ref=lambda: read(self.bid[0]),
                get_page=lambda _uid: read(page),
            )
        )
        uid, _dialog = self.requested(_regions(True))
        base_tokens = dict(self.store.get(uid).base_tokens)
        self.assertGreater(set(base_tokens), {"page_drawing:page-1"})
        self.store._token_reader = reader
        check = self.new_check(reader.plan_drawings)
        answers = []
        check(uid, answers.append)
        self.wait_for(lambda: answers)
        self.assertEqual(list(answers[0]), ["page_drawing:page-1"])
        self.assertRegex(answers[0]["page_drawing:page-1"], "^[0-9a-f]{16}$")
        self.assertTrue(threads)
        self.assertEqual(set(threads), {threading.current_thread()})

    def test_only_the_drawings_of_the_proposal_are_looked_up(self):
        _uid, dialog = self.requested(_regions(True))
        dialog.accept_button.click()
        self.finish()
        changeset = self.applier.calls[0]
        self.assertEqual(
            self.planned,
            [(changeset.database_id, changeset.bid_uid, ("page_drawing:page-1",))],
        )

    def assert_refused_and_usable_again(self, uid, dialog):
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        self.assertEqual(
            dialog.error_label.text(),
            AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
        )
        self.assertTrue(dialog.accept_button.isEnabled())

    def test_a_check_that_cannot_start_is_refused_and_the_window_stays_usable(self):
        errors = self.slot_errors()
        uid, dialog = self.requested(_regions(True))
        with (
            mock.patch.object(
                threading.Thread, "start", side_effect=RuntimeError("secret path")
            ),
            self.assertLogs(LOGGER, "WARNING") as logs,
        ):
            dialog.accept_button.click()
            self.finish()
        self.assertEqual(errors, [])
        self.assert_refused_and_usable_again(uid, dialog)
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("secret", " ".join(logs.output))
        dialog.accept_button.click()
        self.finish()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])

    def test_a_check_that_cannot_be_planned_is_refused_the_same_way(self):
        uid, dialog = self.requested(_regions(True))
        self.plan_failure = KeyError("secret path")
        with self.assertLogs(LOGGER, "WARNING") as logs:
            dialog.accept_button.click()
            self.finish()
        self.assertEqual(self.readers, [])
        self.assert_refused_and_usable_again(uid, dialog)
        self.assertIn("KeyError", logs.output[0])
        self.assertNotIn("secret", " ".join(logs.output))
        self.plan_failure = None
        dialog.accept_button.click()
        self.finish()
        self.assertEqual([item.uid for item in self.applier.calls], [uid])

    def test_an_apply_request_gets_its_answer_when_the_check_cannot_start(self):
        uid = self.proposals.add(_regions(True)).uid
        received = []
        with (
            mock.patch.object(threading.Thread, "start", side_effect=RuntimeError()),
            self.assertLogs(LOGGER, "WARNING"),
        ):
            self.check(uid, received.append)
            self.finish()
        self.assertEqual(received, [{}])

    def test_closing_the_application_while_waiting_applies_nothing(self):
        uid, _dialog = self.waiting()
        self.controller.cleanup()
        self.finish()
        self.assertEqual(self.applier.calls, [])
        self.assertEqual(self.store.get(uid).status, STATUS_PENDING_APPROVAL)
        received = []
        self.release.clear()
        self.check(uid, received.append)
        self.finish()
        self.assertEqual(received, [])


if __name__ == "__main__":
    unittest.main()
