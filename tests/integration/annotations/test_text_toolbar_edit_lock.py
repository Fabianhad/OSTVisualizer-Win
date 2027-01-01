"""The text toolbar, inline editing and placement on the real plan view, with
the real plan handler and a SQL lease service that answers when told."""

import os
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import uuid

from PySide6 import QtCore, QtWidgets
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest

from ost_visualizer.application.dtos.collaboration_dtos import (
    AuthoritativeMutationResult,
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseResult,
    LockHolder,
    MutationOutcomeStatus,
    QueuedMutationResult,
    SynchronizationState,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.annotation import ANNOTATION_TYPE_NAMED_VIEW
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.components.plan_view import view as view_module
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.config import LOCK_REFUSAL_NOTICE_MS
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.handlers.plan_view_action_handler import (
    PlanViewActionHandler,
)
from ost_visualizer.presentation.managers.ui_access_manager import Feature
from ost_visualizer.presentation.modes.cursor import (
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_SELECT,
)
from ost_visualizer.presentation.utils import messagebox
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER,
)
from tests.integration.surfaces.test_own_completion_projection import (
    _ALL_KINDS,
    _annotation,
    _DetachedHarness,
    _Harness,
)
from tests.presentation.handlers.test_plan_view_action_handler import (
    FakeAccess,
    FakeAnnotationWriteService,
    FakeDeferredPersistence,
    FakeEventBus,
    FakeSettingsBar,
    FakeUndoService,
    FakeWriteService,
)

HELD = "This item is being edited by Alice on PC-7."
DELETED = SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER


class _NoticeBus(FakeEventBus):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.notices = []

    def publish(self, event_name, **event_payload):
        super().publish(event_name, **event_payload)
        if event_name is getattr(AppEvents, "LOCK_REFUSAL_NOTICE", None):
            self.notices.append(event_payload["message"])
            UIEventCoordinator._on_lock_refusal_notice(
                SimpleNamespace(_status_panel=self.panel), **event_payload
            )


class _Surface:
    def __init__(self, case, annotations, *, sql=True):
        self.harness = _Harness(case, annotations=annotations)
        self.harness.data.get_takeoff = self._takeoff
        self.plan = self.harness.plan
        self.plan.set_editing_enabled(True)
        self.write = FakeWriteService()
        self.write.sql_collaboration_mutations = sql
        annotation_writes = FakeAnnotationWriteService()
        self.write.annotation_write_service = annotation_writes
        self.status = StatusPanel()
        case.addCleanup(self.status.deleteLater)
        self.status.set_collaboration_state("healthy", "Connected")
        self.shown_notices = []
        label = self.status.plan_edit_notice_label
        set_text = label.setText
        label.setText = lambda text: (self.shown_notices.append(text), set_text(text))
        self.bus = _NoticeBus(self.status)
        self.handler = PlanViewActionHandler(
            plan_view=self.plan,
            ui_state_manager=self.harness.state,
            project_data_svc=self.harness.data,
            project_write_svc=self.write,
            annotation_write_svc=annotation_writes,
            settings_bar=FakeSettingsBar(),
            undo_svc=FakeUndoService(),
            event_bus=self.bus,
            deferred_persistence_manager=FakeDeferredPersistence(),
            ui_access_manager=FakeAccess(set(Feature)),
        )
        self.plan.geometry_edit_lease_requested.connect(
            self.handler.on_geometry_edit_lease_requested
        )
        self.plan.plan_item_selection_changed.connect(
            self.handler.on_plan_item_selection_changed
        )

    def _takeoff(self, uid):
        return next(
            (row for row in self.harness.data.takeoffs if row.uid == str(uid)), None
        )

    def toolbar_visible(self):
        return not self.plan._condition_text_toolbar.isHidden()

    def requested(self, index=-1):
        return {
            resource.resource_id
            for resource in self.write.edit_lease_requests[index][1]
        }

    def answer(self, granted, message="", index=-1):
        database_id, resources, dependencies, options, callback = (
            self.write.edit_lease_requests[index]
        )
        if not granted:
            callback(EditLeaseResult(False, message))
            return None
        handle = EditLeaseHandle(
            database_id=database_id,
            draft_id=f"draft-{len(self.write.edit_lease_requests)}",
            runtime_generation=3,
            operation_id=options["operation_id"],
            owning_surface=options["owning_surface"],
            resources=resources,
            dependency_resources=dependencies,
        )
        callback(EditLeaseResult(True, handle=handle))
        return handle

    def select_text(self, uid):
        self.plan.set_selected_uids({uid})
        self.plan._select_text_annotation_label(uid)

    def editing(self):
        return self.plan.is_text_annotation_inline_edit_active()

    def notice(self):
        label = self.status.plan_edit_notice_label
        return "" if label.isHidden() else label.text()

    def click(self, uid, *, double=False):
        plan = self.plan
        plan.resize(800, 600)
        plan.show()
        item = plan._text_annotation_item(uid)
        point = plan.mapFromScene(item.sceneBoundingRect().center())
        press = QTest.mouseDClick if double else QTest.mouseClick
        press(plan.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)


class _Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.dialogs = []
        report = patch.object(
            messagebox,
            "_report",
            side_effect=lambda *args, **_kwargs: self.dialogs.append(args),
        )
        report.start()
        self.addCleanup(report.stop)
        for name in ("warning", "critical", "information", "question", "exec"):
            box = patch.object(
                QtWidgets.QMessageBox,
                name,
                side_effect=lambda *args, _name=name, **_kwargs: self.dialogs.append(
                    (_name, args)
                ),
            )
            box.start()
            self.addCleanup(box.stop)

    def surface(self, *annotations, sql=True):
        return _Surface(
            self,
            annotations
            or (_annotation("text", "42"), _annotation("dimension", "43", 120)),
            sql=sql,
        )


class TextToolbarWaitsForTheLockTests(_Case):
    """2026-12-18: on two computers with one bid, selecting a text showed the
    text toolbar on both; the second only learned of the lock when its first
    change was refused (Editing Unavailable six seconds later)."""

    def test_a_selected_text_shows_the_toolbar_only_once_its_lock_is_granted(self):
        surface = self.surface()
        surface.select_text("42")
        self.assertFalse(surface.toolbar_visible())
        self.assertEqual(surface.requested(), {"text/42"})
        surface.answer(True)
        self.assertTrue(surface.toolbar_visible())

    def test_the_toolbar_is_filled_from_the_text_as_it_is_when_the_lock_arrives(self):
        surface = self.surface()
        plan = surface.plan
        surface.select_text("42")
        self.assertFalse(plan._condition_text_bold_btn.isChecked())
        item = plan._text_annotation_item("42")
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        surface.answer(True)
        self.assertTrue(surface.toolbar_visible())
        self.assertTrue(plan._condition_text_bold_btn.isChecked())

    def test_clicking_a_text_never_flashes_the_toolbar_before_the_reply(self):
        surface = self.surface()
        plan = surface.plan
        plan.resize(800, 600)
        plan.show()
        item = plan._text_annotation_item("42")
        point = plan.mapFromScene(item.sceneBoundingRect().center())
        shown = []
        toolbar = plan._condition_text_toolbar
        show = toolbar.show
        toolbar.show = lambda: (shown.append("show"), show())
        QTest.mouseClick(plan.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(set(plan.get_selected_uids()), {"42"})
        self.assertFalse(surface.toolbar_visible())
        self.assertEqual(shown, [])
        surface.answer(False, HELD)
        self.assertEqual(shown, [])
        self.assertEqual(set(plan.get_selected_uids()), set())
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.notice(), HELD)

    def test_a_dimension_text_waits_for_the_lock_of_its_dimension(self):
        surface = self.surface()
        label = surface.plan._dimension_label_text_item("43")
        self.assertTrue(surface.plan._select_dimension_text_label(label))
        self.assertFalse(surface.toolbar_visible())
        self.assertEqual(surface.requested(), {"dimension/43"})
        handle = surface.answer(True)
        self.assertTrue(surface.toolbar_visible())
        surface.plan._clear_text_selection()
        self.assertEqual(surface.write.ended_edit_leases, [handle])
        self.assertFalse(surface.toolbar_visible())

    def test_a_refused_text_shows_one_message_and_nothing_to_edit(self):
        surface = self.surface()
        surface.select_text("42")
        surface.plan._begin_text_annotation_edit("42")
        surface.answer(False, HELD)
        self.assertFalse(surface.toolbar_visible())
        self.assertFalse(surface.editing())
        self.assertEqual(set(surface.plan.get_selected_uids()), set())
        self.assertEqual(surface.plan._selection_items, [])
        self.assertIsNone(surface.plan._selected_text_item)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.shown_notices, [HELD])
        surface.answer(True)
        self.assertFalse(surface.toolbar_visible())
        self.assertFalse(surface.editing())

    def test_inline_editing_starts_only_once_the_lock_is_granted(self):
        surface = self.surface()
        surface.select_text("42")
        surface.plan._begin_text_annotation_edit("42")
        self.assertFalse(surface.editing())
        surface.answer(True)
        self.assertTrue(surface.editing())
        self.assertTrue(surface.toolbar_visible())

    def test_renaming_a_named_view_waits_for_its_lock(self):
        surface = self.surface(_annotation(ANNOTATION_TYPE_NAMED_VIEW, "50"))
        surface.plan.set_selected_uids({"50"})
        self.assertFalse(surface.plan._begin_named_view_rename("50"))
        self.assertFalse(surface.editing())
        surface.answer(True)
        self.assertTrue(surface.editing())

    def test_a_lost_lock_ends_editing_and_the_reclaim_brings_it_back(self):
        surface = self.surface()
        surface.select_text("42")
        surface.plan._begin_text_annotation_edit("42")
        handle = surface.answer(True)
        self.assertTrue(surface.editing())
        surface.handler.on_edit_lease_lost(
            EditLeaseLoss(
                database_id=handle.database_id,
                draft_id=handle.draft_id,
                runtime_generation=handle.runtime_generation,
                operation_id=handle.operation_id,
                owning_surface=handle.owning_surface,
                resources=handle.resources,
                reason="trust-lost",
            )
        )
        self.assertFalse(surface.toolbar_visible())
        self.assertFalse(surface.editing())
        self.assertEqual(set(surface.plan.get_selected_uids()), {"42"})
        count = len(surface.write.edit_lease_requests)
        surface.handler.reclaim_geometry_edit_lease()
        self.assertEqual(len(surface.write.edit_lease_requests), count + 1)
        surface.answer(True)
        surface.plan._select_text_annotation_label("42")
        self.assertTrue(surface.toolbar_visible())
        self.assertEqual(len(surface.write.edit_lease_requests), count + 1)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.bus.notices, [])

    def test_editing_after_a_dimension_text_waits_for_the_text_alone(self):
        """Hunt seed 171 (2026-12-18): a dimension text shown beside the
        selected text locks both; editing the text moves the toolbar back to
        it, which asks again for the text alone, so editing waits for that."""
        surface = self.surface(
            _annotation("text", "44"), _annotation("dimension", "43", 120)
        )
        surface.select_text("44")
        surface.answer(True)
        label = surface.plan._dimension_label_text_item("43")
        surface.plan._select_dimension_text_label(label)
        self.assertEqual(surface.requested(), {"text/44", "dimension/43"})
        surface.answer(True)
        surface.plan._begin_text_annotation_edit("44")
        self.assertEqual(surface.requested(), {"text/44"})
        self.assertFalse(surface.editing())
        self.assertFalse(surface.toolbar_visible())
        surface.answer(True)
        self.assertTrue(surface.editing())
        self.assertTrue(surface.toolbar_visible())

    def test_access_needs_no_lock_and_shows_the_toolbar_at_once(self):
        surface = self.surface(sql=False)
        surface.select_text("42")
        self.assertTrue(surface.toolbar_visible())
        surface.plan._begin_text_annotation_edit("42")
        self.assertTrue(surface.editing())
        self.assertEqual(surface.write.edit_lease_requests, [])


class TextToolbarWaitsForTheSaveTests(_Case):
    """2026-12-24, owner answer 58: a second change of a takeoff's label, made
    while the first was still being saved, was refused as a change of another
    session. The toolbar takes no input until the save is answered."""

    def setUp(self):
        super().setUp()
        self.open_plan()

    def open_plan(self):
        self.current = self.surface(_annotation("text", "42"))
        self.plan = self.current.plan
        self.plan.condition_text_properties_flushed.connect(
            self.current.handler.on_condition_text_properties_flushed
        )
        self.takeoffs = [
            Takeoff(
                uid=uid,
                page_uid="page-1",
                condition_uid="c1",
                position=[0.0] * 4,
                name_font_name="Arial",
                name_font_color=0,
                name_font_size=9,
            )
            for uid in ("7", "8")
        ]
        self.current.harness.data.takeoffs = self.takeoffs
        self.plan._current_takeoffs = {row.uid: row for row in self.takeoffs}
        self.labels = {row.uid: self.label(row.uid) for row in self.takeoffs}
        self.select("7")

    def label(self, uid):
        label = QtWidgets.QGraphicsTextItem("Condition")
        for role, value in enumerate((uid, "c1", "condition_label", "display_name")):
            label.setData(role, value)
        self.plan._scene.addItem(label)
        self.plan._register_uid_items(uid, [label])
        return label

    def select(self, uid):
        self.plan._select_condition_text_label(self.labels[uid])
        self.current.answer(True)

    @property
    def saves(self):
        return self.current.write.queued_properties

    def press(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def finish(self, status):
        self.saves[-1][-1](
            QueuedMutationResult(
                database_id=self.saves[-1][0],
                runtime_generation=3,
                operation_id=str(uuid.uuid4()),
                outcome_status=status,
                authoritative_result=AuthoritativeMutationResult(),
            )
        )

    def test_a_second_change_waits_for_the_answer_to_the_first(self):
        for status in (
            MutationOutcomeStatus.COMMITTED,
            MutationOutcomeStatus.CONFLICT,
            MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
            MutationOutcomeStatus.CANCELLED_BEFORE_START,
        ):
            with self.subTest(status=status):
                self.open_plan()
                self.press(self.plan._condition_text_bold_btn)
                self.assertEqual(len(self.saves), 1)
                for button in (
                    self.plan._condition_text_italic_btn,
                    self.plan._condition_text_underline_btn,
                ):
                    self.press(button)
                    self.assertFalse(button.isEnabled())
                    self.assertFalse(button.isChecked())
                self.assertTrue(self.current.toolbar_visible())
                self.assertEqual(len(self.saves), 1)
                self.finish(status)
                self.assertTrue(self.plan._condition_text_italic_btn.isEnabled())
                saved = status == MutationOutcomeStatus.COMMITTED
                self.assertEqual(self.takeoffs[0].name_font_bold, saved)
                if not saved:
                    self.labels["7"] = self.label("7")
                    self.select("7")
                self.press(self.plan._condition_text_italic_btn)
                self.assertEqual(len(self.saves), 2)

    def test_a_save_without_an_answer_yet_keeps_the_toolbar_closed(self):
        self.press(self.plan._condition_text_bold_btn)
        self.finish(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN)
        self.assertFalse(self.plan._condition_text_italic_btn.isEnabled())
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertTrue(self.plan._condition_text_italic_btn.isEnabled())

    def test_only_the_toolbar_of_the_saving_takeoff_is_closed(self):
        self.press(self.plan._condition_text_bold_btn)
        self.select("8")
        self.assertTrue(self.plan._condition_text_bold_btn.isEnabled())
        self.press(self.plan._condition_text_bold_btn)
        self.assertEqual([save[3][0][0] for save in self.saves], ["7", "8"])
        self.saves[0][-1](
            QueuedMutationResult(
                database_id=self.saves[0][0],
                runtime_generation=3,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.COMMITTED,
                authoritative_result=AuthoritativeMutationResult(),
            )
        )
        self.assertFalse(self.plan._condition_text_bold_btn.isEnabled())
        self.select("7")
        self.assertTrue(self.plan._condition_text_bold_btn.isEnabled())

    def test_the_toolbar_of_a_text_annotation_stays_open_during_a_save(self):
        self.plan._select_text_annotation_label("42")
        self.current.answer(True)
        self.assertTrue(self.current.toolbar_visible())
        self.plan.set_pending_mutation_uids({"7", "42"})
        self.assertTrue(self.plan._condition_text_bold_btn.isEnabled())

    def test_a_change_that_arrives_during_the_save_is_ignored(self):
        self.press(self.plan._condition_text_bold_btn)
        self.plan._condition_text_size_combo.setCurrentText("24")
        self.assertEqual(len(self.saves), 1)
        self.assertNotEqual(self.labels["7"].font().pointSize(), 24)

        def choose_while_saving(*_args):
            self.plan.set_pending_mutation_uids({"7"})
            return QColor("#123456")

        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertNotEqual(self.plan._condition_text_size_combo.currentText(), "24")
        with patch.object(view_module.QColorDialog, "getColor", choose_while_saving):
            self.plan._pick_condition_text_color()
        self.assertEqual(len(self.saves), 1)
        self.assertNotEqual(self.labels["7"].defaultTextColor().name(), "#123456")

    def open_window(self):
        window = QtWidgets.QWidget()
        self.addCleanup(window.close)
        layout = QtWidgets.QVBoxLayout(window)
        for widget in (self.plan, QtWidgets.QLineEdit()):
            layout.addWidget(widget)
        self.addCleanup(self.plan.setParent, None)
        window.show()
        window.activateWindow()
        self.app.processEvents()

    def test_the_keyboard_returns_to_the_control_after_the_save(self):
        self.open_window()
        combo = self.plan._condition_text_size_combo
        combo.setFocus()
        self.assertIs(QtWidgets.QApplication.focusWidget(), combo)
        combo.setCurrentText("24")
        self.assertEqual(len(self.saves), 1)
        self.assertIsNone(QtWidgets.QApplication.focusWidget())
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertIs(QtWidgets.QApplication.focusWidget(), combo)

    def test_the_keyboard_stays_where_the_person_moved_it(self):
        self.open_window()
        combo = self.plan._condition_text_size_combo
        combo.setFocus()
        combo.setCurrentText("24")
        self.plan.setFocus()
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertIs(QtWidgets.QApplication.focusWidget(), self.plan)

    def refresh_with_new_labels(self):
        build = self.plan._build_current_overlay_items

        def build_with_labels(*args):
            build(*args)
            self.labels = {row.uid: self.label(row.uid) for row in self.takeoffs}

        with patch.object(self.plan, "_build_current_overlay_items", build_with_labels):
            refreshed = self.plan.refresh_current_page_overlays(
                self.plan._current_page,
                self.takeoffs,
                {},
                {},
                bid_ref=self.plan._current_bid_ref,
                annotations=[],
                force_overlay_refresh=True,
            )
        self.assertIs(refreshed, True)

    def test_a_page_refresh_during_the_save_keeps_the_toolbar_closed(self):
        self.press(self.plan._condition_text_bold_btn)
        old_label = self.labels["7"]
        self.refresh_with_new_labels()
        self.assertIsNot(self.labels["7"], old_label)
        self.assertIs(self.plan._selected_text_item, self.labels["7"])
        self.assertFalse(self.plan._condition_text_italic_btn.isEnabled())
        self.press(self.plan._condition_text_italic_btn)
        self.assertEqual(len(self.saves), 1)
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertTrue(self.plan._condition_text_italic_btn.isEnabled())
        self.press(self.plan._condition_text_italic_btn)
        self.assertEqual(len(self.saves), 2)

    def test_a_label_chosen_again_during_its_save_takes_no_input(self):
        self.press(self.plan._condition_text_bold_btn)
        self.select("8")
        self.assertTrue(self.plan._condition_text_italic_btn.isEnabled())
        self.select("7")
        self.assertTrue(self.current.toolbar_visible())
        self.assertFalse(self.plan._condition_text_italic_btn.isEnabled())
        self.press(self.plan._condition_text_italic_btn)
        self.assertEqual(len(self.saves), 1)
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertTrue(self.plan._condition_text_italic_btn.isEnabled())

    def test_every_control_waits_for_the_save_and_opens_no_dialog(self):
        plan = self.plan
        controls = (
            plan._condition_text_font_combo,
            plan._condition_text_size_combo,
            plan._condition_text_bold_btn,
            plan._condition_text_italic_btn,
            plan._condition_text_underline_btn,
            plan._condition_text_color_btn,
        )
        self.assertEqual({item.isEnabled() for item in controls}, {True})
        self.press(plan._condition_text_bold_btn)
        self.assertEqual({item.isEnabled() for item in controls}, {False})
        with patch.object(view_module.QColorDialog, "getColor") as dialog:
            self.press(plan._condition_text_color_btn)
        dialog.assert_not_called()
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertEqual({item.isEnabled() for item in controls}, {True})

    def test_a_label_left_during_its_save_frees_the_toolbar_for_the_next_text(self):
        self.press(self.plan._condition_text_bold_btn)
        self.plan._clear_text_selection()
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertFalse(self.current.toolbar_visible())
        self.select("8")
        self.assertTrue(self.current.toolbar_visible())
        self.press(self.plan._condition_text_bold_btn)
        self.assertEqual([save[3][0][0] for save in self.saves], ["7", "8"])

    def test_a_later_save_does_not_take_the_keyboard_to_an_earlier_control(self):
        self.open_window()
        combo = self.plan._condition_text_size_combo
        combo.setFocus()
        combo.setCurrentText("24")
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.plan.setFocus()
        self.plan._condition_text_bold_btn.click()
        self.assertEqual(len(self.saves), 2)
        self.plan.clearFocus()
        self.assertIsNone(QtWidgets.QApplication.focusWidget())
        self.finish(MutationOutcomeStatus.COMMITTED)
        self.assertIsNone(QtWidgets.QApplication.focusWidget())


class LockRefusalIsAStatusMessageTests(_Case):
    """2026-12-18: a refused lock opened an Editing Unavailable dialog; it is
    now one short status message naming the holder and nothing is selected."""

    def test_a_refused_click_shows_no_dialog_and_one_status_message(self):
        surface = self.surface()
        surface.click("42")
        self.assertEqual(surface.requested(), {"text/42"})
        surface.answer(False, HELD)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.notice(), HELD)
        self.assertEqual(surface.shown_notices, [HELD])
        self.assertEqual(set(surface.plan.get_selected_uids()), set())
        self.assertFalse(surface.toolbar_visible())
        self.assertEqual(surface.plan._selection_items, [])

    def test_repeated_clicks_on_the_same_item_neither_repeat_nor_stack(self):
        surface = self.surface()
        for _click in range(4):
            surface.click("42")
            surface.answer(False, HELD)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.shown_notices, [HELD])
        self.assertEqual(surface.notice(), HELD)
        self.assertEqual(surface.status.findChildren(QtWidgets.QMessageBox), [])

    def test_the_message_clears_after_a_few_seconds(self):
        surface = self.surface()
        timer = surface.status._lock_refusal_notice_timer
        self.assertFalse(timer.isActive())
        surface.click("42")
        surface.answer(False, HELD)
        self.assertEqual(surface.notice(), HELD)
        self.assertTrue(timer.isActive())
        self.assertTrue(timer.isSingleShot())
        self.assertEqual(timer.interval(), LOCK_REFUSAL_NOTICE_MS)
        timer.timeout.emit()
        self.assertEqual(surface.notice(), "")
        self.assertFalse(timer.isActive())

    def test_a_more_important_status_is_never_overwritten(self):
        surface = self.surface()
        surface.status.set_collaboration_mutation_state("recovering", 1, "Busy")
        before = surface.status.collaboration_label.text()
        surface.click("42")
        surface.answer(False, HELD)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.notice(), "")
        self.assertEqual(surface.status.collaboration_label.text(), before)
        self.assertFalse(surface.status.collaboration_label.isHidden())

    def test_double_click_on_a_locked_text_opens_no_dialog_and_no_editor(self):
        surface = self.surface()
        surface.click("42", double=True)
        self.assertFalse(surface.editing())
        surface.answer(False, HELD)
        self.assertEqual(self.dialogs, [])
        self.assertFalse(surface.editing())
        self.assertFalse(surface.toolbar_visible())
        self.assertEqual(set(surface.plan.get_selected_uids()), set())
        self.assertEqual(surface.notice(), HELD)

    def test_a_refused_write_is_a_status_message_too(self):
        surface = self.surface()
        surface.handler._notify_lost_edit(
            QueuedMutationResult(
                database_id=surface.harness.bid_ref.file_path,
                runtime_generation=1,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.CONFLICT,
                message=HELD,
                lock_holder=LockHolder("Alice", "PC-7"),
            ),
            ("42",),
        )
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.status.unsaved_change_label.text(), HELD)
        self.assertFalse(surface.status.unsaved_change_label.isHidden())


class PlacedItemIsLockedTests(_Case):
    """2026-12-18: after placing an annotation the new item was selected but
    unlocked, so the other computer could select and move it."""

    def test_every_annotation_type_selected_after_placement_requests_its_lock(self):
        for kind in _ALL_KINDS:
            with self.subTest(kind=kind):
                surface = self.surface(_annotation(kind, "77"))
                surface.plan.set_selected_uids({"77"})
                self.assertEqual(surface.requested(), {f"{kind}/77"})
                surface.answer(True)
                self.assertTrue(surface.plan.request_geometry_edit_lease({"77"}))

    def test_a_placed_text_is_selected_and_locked_by_its_placer(self):
        """The first text placed in a session takes the same path as every
        later one: the draft goes, the insert commits, the new text is selected
        and that selection asks for its lock."""
        surface = self.surface()
        plan = surface.plan
        plan.text_annotation_created.connect(surface.handler.on_text_annotation_created)
        self.assertTrue(
            plan.begin_text_annotation_draft([5.0, 5.0, 80.0, 24.0], "page-1")
        )
        plan._active_inline_text_item().setPlainText("New text")
        plan._finish_active_inline_text_edit(commit=True)
        _database, payload, _options, complete = surface.write.queued_pastes[-1]
        placed = _annotation("text", "88", 200)
        surface.harness.data.annotations.append(placed)
        surface.harness.viewer.update_plan_view(surface.harness.data.page.uid)
        self.assertIsNotNone(plan.get_annotation("88"))
        requests = len(surface.write.edit_lease_requests)
        complete(
            QueuedMutationResult(
                database_id=surface.harness.bid_ref.file_path,
                runtime_generation=1,
                operation_id=str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.COMMITTED,
                authoritative_result=AuthoritativeMutationResult(
                    created_resource_ids=("88",),
                    created_uid_maps=(
                        ("annotations", ((payload.annotation_source_uids[0], "88"),)),
                    ),
                ),
            )
        )
        self.assertEqual(set(plan.get_selected_uids()), {"88"})
        self.assertEqual(len(surface.write.edit_lease_requests), requests + 1)
        self.assertEqual(surface.requested(), {"text/88"})
        surface.answer(True)
        self.assertTrue(plan.request_geometry_edit_lease({"88"}))

    def test_deselecting_the_placed_item_releases_its_lock(self):
        surface = self.surface(_annotation("line", "77"))
        surface.plan.set_selected_uids({"77"})
        handle = surface.answer(True)
        surface.plan.set_selected_uids(set())
        self.assertEqual(surface.write.ended_edit_leases, [handle])

    def test_a_text_draft_is_never_locked_until_it_exists(self):
        surface = self.surface()
        self.assertTrue(
            surface.plan.begin_text_annotation_draft([5.0, 5.0, 80.0, 24.0], "page-1")
        )
        self.assertTrue(surface.toolbar_visible())
        self.assertTrue(surface.editing())
        self.assertTrue(
            all(
                not resources
                for _db, resources, *_rest in surface.write.edit_lease_requests
            )
        )


class ItemDeletedBeforeTheGrantTests(_Case):
    """2026-12-21 (Phase G): the coordinator refuses the lock of an item another
    user deleted before the grant with DELETED. Every plan surface takes it as
    any refusal: one status message, no dialog, nothing left selected, no text
    toolbar or inline editor, and a drag or nudge writes nothing."""

    @staticmethod
    def flushed(plan):
        moves = []
        plan.positions_flushed.connect(lambda *args: moves.append(args))
        return moves

    @staticmethod
    def drag(plan, uid):
        plan.resize(800, 600)
        plan.show()
        (item, *_rest) = plan._uid_to_items[uid]
        start = plan.mapFromScene(item.sceneBoundingRect().center())
        end = start + QtCore.QPoint(40, 25)
        viewport = plan.viewport()
        QTest.mousePress(viewport, QtCore.Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(viewport, end)
        QTest.mouseRelease(viewport, QtCore.Qt.MouseButton.LeftButton, pos=end)

    def assert_nothing_written(self, write, moves):
        self.assertEqual(moves, [])
        self.assertEqual(write.queued_geometry, [])
        annotation_writes = write.annotation_write_service
        if annotation_writes is not None:
            self.assertEqual(annotation_writes.position_calls, [])
        self.assertEqual(self.dialogs, [])

    def test_the_toolbar_and_the_inline_editor_stay_closed(self):
        surface = self.surface()
        surface.click("42", double=True)
        surface.answer(False, DELETED)
        self.assertFalse(surface.toolbar_visible())
        self.assertFalse(surface.editing())
        self.assertEqual(set(surface.plan.get_selected_uids()), set())
        self.assertEqual(self.dialogs, [])
        self.assertEqual(surface.shown_notices, [DELETED])

    def test_a_drag_or_nudge_of_the_deleted_item_writes_nothing(self):
        surface = self.surface()
        plan = surface.plan
        moves = self.flushed(plan)
        self.drag(plan, "42")
        self.assertEqual(surface.requested(), {"text/42"})
        QTest.keyClick(plan, QtCore.Qt.Key.Key_Right)
        surface.answer(False, DELETED)
        QTest.keyClick(plan, QtCore.Qt.Key.Key_Right)
        self.assertEqual(set(plan.get_selected_uids()), set())
        self.drag(plan, "42")
        self.assertEqual(len(surface.write.edit_lease_requests), 2)
        self.assert_nothing_written(surface.write, moves)
        self.assertEqual(surface.shown_notices, [DELETED])

    def test_the_detached_window_drops_the_item_with_one_message(self):
        harness = DetachedWindowTextLockTests.window(self)
        plan = harness.plan
        moves = self.flushed(plan)
        plan.set_selected_uids({"42"})
        plan._select_text_annotation_label("42")
        QTest.keyClick(plan, QtCore.Qt.Key.Key_Right)
        DetachedWindowTextLockTests.answer(self, harness, False, DELETED)
        QTest.keyClick(plan, QtCore.Qt.Key.Key_Right)
        self.assertFalse(harness.toolbar_visible())
        self.assertEqual(set(plan.get_selected_uids()), set())
        self.assert_nothing_written(harness.write, moves)
        self.assertEqual(harness.window.statusBar().currentMessage(), DELETED)


class DetachedWindowTextLockTests(_Case):
    """2026-12-18: the detached window shows the same text toolbar and places
    the same annotations; it follows the same lock rules."""

    def window(self):
        harness = _DetachedHarness(
            self,
            annotations=[_annotation("text", "42"), _annotation("line", "43", 120)],
        )
        harness.write.sql_collaboration_mutations = True
        harness.window._file_path = harness.bid_ref.file_path
        harness.toolbar_visible = lambda: (
            not harness.plan._condition_text_toolbar.isHidden()
        )
        harness.lock_requests = harness.write.edit_lease_requests
        return harness

    def answer(self, harness, granted, message=""):
        surface = _Surface.__new__(_Surface)
        surface.write = harness.write
        return surface.answer(granted, message)

    def test_the_toolbar_waits_for_the_lock_and_a_refusal_drops_the_text(self):
        harness = self.window()
        harness.plan.set_selected_uids({"42"})
        harness.plan._select_text_annotation_label("42")
        self.assertFalse(harness.toolbar_visible())
        self.assertEqual(
            [ref.resource_id for ref in harness.lock_requests[-1][1]], ["text/42"]
        )
        self.assertEqual(
            harness.lock_requests[-1][3]["owning_surface"], "detached-plan"
        )
        self.answer(harness, False, HELD)
        self.assertFalse(harness.toolbar_visible())
        self.assertEqual(set(harness.plan.get_selected_uids()), set())
        self.assertEqual(self.dialogs, [])
        self.assertEqual(harness.window.statusBar().currentMessage(), HELD)

    def test_the_detached_toolbar_is_filled_when_the_lock_arrives(self):
        harness = self.window()
        plan = harness.plan
        plan.set_selected_uids({"42"})
        plan._select_text_annotation_label("42")
        item = plan._text_annotation_item("42")
        font = item.font()
        font.setItalic(True)
        item.setFont(font)
        self.answer(harness, True)
        self.assertTrue(harness.toolbar_visible())
        self.assertTrue(plan._condition_text_italic_btn.isChecked())

    def test_a_refused_selection_is_one_short_status_message(self):

        harness = self.window()
        posted = []
        harness.window.statusBar().messageChanged.connect(posted.append)
        timer = harness.window._lock_refusal_notice_timer
        self.assertEqual(timer.interval(), LOCK_REFUSAL_NOTICE_MS)
        for _click in range(3):
            harness.plan.set_selected_uids({"42"})
            self.answer(harness, False, HELD)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(posted, [HELD])
        self.assertEqual(set(harness.plan.get_selected_uids()), set())
        self.assertTrue(timer.isActive())
        timer.timeout.emit()
        self.assertEqual(harness.window.statusBar().currentMessage(), "")

    def test_a_placed_item_is_locked_and_reclaimed_after_a_lost_lock(self):
        harness = self.window()
        harness.plan.set_selected_uids({"43"})
        handle = self.answer(harness, True)
        harness.bus.publish(
            AppEvents.EDIT_LEASE_LOST,
            loss=EditLeaseLoss(
                database_id=handle.database_id,
                draft_id=handle.draft_id,
                runtime_generation=handle.runtime_generation,
                operation_id=handle.operation_id,
                owning_surface=handle.owning_surface,
                resources=handle.resources,
                reason="trust-lost",
            ),
        )
        self.assertTrue(harness.plan._geometry_edit_lease_required)
        self.assertEqual(harness.plan._geometry_edit_lease_uids, set())
        count = len(harness.lock_requests)
        harness.window._on_collaboration_state_changed(
            database_id=harness.bid_ref.file_path,
            state=SynchronizationState.CATCHING_UP.value,
        )
        self.assertEqual(len(harness.lock_requests), count)
        harness.window._on_collaboration_state_changed(
            database_id=harness.bid_ref.file_path,
            state=SynchronizationState.HEALTHY.value,
        )
        self.assertEqual(len(harness.lock_requests), count + 1)
        self.answer(harness, True)
        self.assertTrue(harness.plan.request_geometry_edit_lease({"43"}))


class RefusedTextOnBothPlansTests(_Case):
    """The name of a new view that is refused, and a note left blank, on the main
    plan and in the detached window."""

    BOX = (10.0, 10.0, 90.0, 10.0, 90.0, 60.0, 10.0, 60.0)
    DUPLICATE = ("Named View", "Named view should have a unique name.")
    BLANK = ("Annotation Text", "Annotation text cannot be empty.")

    def surface_of(self, window):
        view = _annotation(ANNOTATION_TYPE_NAMED_VIEW, "43")
        view.properties = {"Text": "Lobby"}
        annotations = [_annotation("text", "42"), view]
        if window == "main":
            surface = self.surface(*annotations)
            surface.plan.set_selection_enabled(True)
            surface.harness.data.get_page_name = lambda _uid: "Page 1"
            surface.plan.set_named_view_name_validator(
                surface.handler._validate_named_view_name
            )
        else:
            surface = _DetachedHarness(self, annotations=annotations)
            surface.write.sql_collaboration_mutations = True
            surface.window._file_path = surface.bid_ref.file_path
            surface.window._named_views = [("43", "page-1", "Page 1", "Lobby")]
        self.dialogs.clear()
        return surface, TabLeavesTheInlineEditorTests.record_saves(surface.plan)

    def told(self):
        return [tuple(args[3:5]) for args in self.dialogs]

    def begin_note_edit(self, surface):
        surface.plan.set_selected_uids({"42"})
        surface.plan._begin_text_annotation_edit("42")
        _Surface.answer(surface, True)
        self.assertEqual(surface.plan._editing_text_annotation_uid, "42")

    def test_a_new_view_with_a_used_name_goes_when_a_note_is_edited(self):
        for window in ("main", "detached"):
            with self.subTest(window):
                surface, saved = self.surface_of(window)
                plan = surface.plan
                self.assertTrue(plan.begin_named_view_draft(list(self.BOX), "page-1"))
                plan._active_inline_text_item().setPlainText(" lobby ")
                self.begin_note_edit(surface)
                shown = {item.uid for item in plan._current_annotations.values()}
                self.assertEqual(shown, {"42", "43"})
                self.assertEqual(self.told(), [self.DUPLICATE])
                self.assertEqual(saved, [])

    def test_a_note_left_blank_is_told_once_and_keeps_its_text(self):
        for window in ("main", "detached"):
            with self.subTest(window):
                surface, saved = self.surface_of(window)
                plan = surface.plan
                self.begin_note_edit(surface)
                item = plan._active_inline_text_item()
                item.setPlainText("  ")
                plan._finish_active_inline_text_edit(commit=True)
                self.assertEqual(self.told(), [self.BLANK])
                self.assertIs(self.dialogs[0][2], plan)
                self.assertEqual(item.toPlainText(), "Hello")
                self.assertFalse(plan.is_text_annotation_inline_edit_active())
                self.assertEqual(saved, [])


class TabLeavesTheInlineEditorTests(_Case):
    """2026-12-22: Tab typed a tab character into the text. Tab and Shift+Tab
    leave every inline editor, with the same result as a click elsewhere."""

    EDITORS = ("text", "text draft", "named view", "named view draft")
    SAVED: ClassVar[dict] = {
        "text": [("edited", "New text")],
        "text draft": [("text placed", "New text")],
        "named view": [("edited", "New text")],
        "named view draft": [("view placed", "New text")],
    }

    def open_editor(self, kind, *, typed="New text"):
        surface = self.surface(
            _annotation("text", "42"), _annotation(ANNOTATION_TYPE_NAMED_VIEW, "43")
        )
        plan = surface.plan
        plan.set_selection_enabled(True)
        window = QtWidgets.QWidget()
        self.addCleanup(window.close)
        layout = QtWidgets.QVBoxLayout(window)
        surface.before = QtWidgets.QLineEdit()
        surface.after = QtWidgets.QLineEdit()
        for widget in (surface.before, plan, surface.after):
            layout.addWidget(widget)
        self.addCleanup(plan.setParent, None)
        surface.window = window
        surface.saved = self.record_saves(plan)
        window.resize(800, 600)
        window.show()
        window.activateWindow()
        plan.setFocus()
        self.app.processEvents()
        if kind is not None:
            self.begin(surface, kind)
            self.type_text(plan, typed)
        return surface

    @staticmethod
    def record_saves(plan):
        saved = []
        plan.annotation_text_properties_flushed.connect(
            lambda changes: saved.extend(
                ("edited", new["Text"]) for _uid, _kind, _old, new in changes
            )
        )
        plan.text_annotation_created.connect(
            lambda _position, _page, properties: saved.append(
                ("text placed", properties["Text"])
            )
        )
        plan.named_view_created.connect(
            lambda _position, _page, properties: saved.append(
                ("view placed", properties["Text"])
            )
        )
        return saved

    def begin(self, surface, kind):
        plan = surface.plan
        if kind == "text":
            surface.select_text("42")
            surface.answer(True)
            self.assertTrue(plan._begin_text_annotation_edit("42"))
        elif kind == "named view":
            plan.set_selected_uids({"43"})
            surface.answer(True)
            self.assertTrue(plan._begin_named_view_rename("43"))
        elif kind == "text draft":
            self.assertTrue(
                plan.begin_text_annotation_draft([60.0, 60.0, 80.0, 24.0], "page-1")
            )
        else:
            box = [10.0, 10.0, 90.0, 10.0, 90.0, 60.0, 10.0, 60.0]
            self.assertTrue(plan.begin_named_view_draft(box, "page-1"))

    @staticmethod
    def type_text(plan, typed):
        plan.handle_inline_text_shortcut("select_all")
        plan.handle_inline_text_shortcut("delete")
        QTest.keyClicks(plan.viewport(), typed)

    @staticmethod
    def press_tab(window, *, back=False):
        modifier = QtCore.Qt.KeyboardModifier
        QTest.keyClick(
            window.windowHandle(),
            QtCore.Qt.Key.Key_Backtab if back else QtCore.Qt.Key.Key_Tab,
            modifier.ShiftModifier if back else modifier.NoModifier,
        )

    def outcome(self, surface):
        plan = surface.plan
        return {
            "editing": surface.editing(),
            "toolbar": surface.toolbar_visible(),
            "saved": list(surface.saved),
            "mode": plan._cursor_mode,
            "selected": set(plan.get_selected_uids()),
            "locks asked": [
                sorted(resource.resource_id for resource in request[1])
                for request in surface.write.edit_lease_requests
            ],
            "locks ended": len(surface.write.ended_edit_leases),
            "texts": {
                uid: annotation.properties.get("Text")
                for uid, annotation in plan._current_annotations.items()
            },
        }

    def test_tab_moves_on_and_ends_the_edit_like_a_click_elsewhere(self):
        for kind in self.EDITORS:
            clicked = self.open_editor(kind)
            QTest.mouseClick(clicked.after, QtCore.Qt.MouseButton.LeftButton)
            expected = self.outcome(clicked)
            self.assertEqual(expected["saved"], self.SAVED[kind])
            self.assertFalse(expected["editing"])
            for back in (False, True):
                with self.subTest(editor=kind, back=back):
                    surface = self.open_editor(kind)
                    self.press_tab(surface.window, back=back)
                    self.assertIs(
                        self.app.focusWidget(),
                        surface.before if back else surface.after,
                    )
                    self.assertEqual(self.outcome(surface), expected)
        self.assertEqual(self.dialogs, [])

    def test_tab_saves_the_text_while_the_pointer_rests_on_the_text_toolbar(self):
        for back in (False, True):
            with self.subTest(back=back):
                surface = self.open_editor("text")
                with patch.object(
                    surface.plan,
                    "_text_toolbar_contains_global_point",
                    return_value=True,
                ):
                    self.press_tab(surface.window, back=back)
                self.assertEqual(surface.saved, self.SAVED["text"])
                self.assertFalse(surface.editing())

    def test_tab_inside_the_text_toolbar_keeps_the_text_open(self):
        surface = self.open_editor("text")
        plan = surface.plan
        plan._condition_text_font_combo.setFocus()
        self.press_tab(surface.window)
        self.assertIs(self.app.focusWidget(), plan._condition_text_size_combo)
        self.assertTrue(surface.editing())
        self.assertEqual(surface.saved, [])

    def test_tab_in_an_empty_draft_types_nothing_and_places_nothing(self):
        for kind in ("text draft", "named view draft"):
            with self.subTest(editor=kind):
                surface = self.open_editor(kind, typed="")
                item = surface.plan._active_inline_text_item()
                self.press_tab(surface.window)
                self.assertIsNot(self.app.focusWidget(), surface.plan)
                self.assertEqual(item.toPlainText(), "")
                self.assertEqual(surface.saved, [])

    def test_tab_with_a_refused_view_name_asks_once_and_keeps_the_name_open(self):
        surface = self.open_editor("named view")
        asked = []
        surface.plan.set_named_view_name_validator(
            lambda name, uid: asked.append((name, uid)) or False
        )
        self.press_tab(surface.window)
        self.assertEqual(asked, [("New text", "43")])
        self.assertIs(self.app.focusWidget(), surface.after)
        self.assertTrue(surface.editing())
        self.assertEqual(
            surface.plan._active_inline_text_item().toPlainText(), "New text"
        )
        self.assertEqual(surface.saved, [])

    def test_escape_still_drops_the_typed_text(self):
        for kind in self.EDITORS:
            with self.subTest(editor=kind):
                surface = self.open_editor(kind)
                QTest.keyClick(surface.plan, QtCore.Qt.Key.Key_Escape)
                self.assertFalse(surface.editing())
                self.assertEqual(surface.saved, [])

    def test_tab_on_a_plan_without_an_editor_only_moves_the_focus(self):
        for mode in (CURSOR_MODE_SELECT, CURSOR_MODE_ANNOTATION_PLACE):
            for back in (False, True):
                with self.subTest(mode=mode, back=back):
                    surface = self.open_editor(None)
                    plan = surface.plan
                    if mode == CURSOR_MODE_ANNOTATION_PLACE:
                        self.assertTrue(plan.activate_annotation_placement("text"))
                    self.assertEqual(plan._cursor_mode, mode)
                    expected = self.outcome(surface)
                    self.press_tab(surface.window, back=back)
                    self.assertIs(
                        self.app.focusWidget(),
                        surface.before if back else surface.after,
                    )
                    self.assertEqual(self.outcome(surface), expected)

    def test_tab_on_the_plan_after_an_edit_moves_the_focus(self):
        for kind in self.EDITORS:
            for ending in ("saved", "cancelled"):
                for back in (False, True):
                    with self.subTest(editor=kind, ending=ending, back=back):
                        surface = self.open_editor(kind)
                        plan = surface.plan
                        plan._finish_active_inline_text_edit(commit=ending == "saved")
                        surface.after.setFocus()
                        plan.setFocus()
                        expected = self.outcome(surface)
                        self.press_tab(surface.window, back=back)
                        self.assertIs(
                            self.app.focusWidget(),
                            surface.before if back else surface.after,
                        )
                        self.assertEqual(self.outcome(surface), expected)

    def test_shift_tab_from_the_text_toolbar_returns_to_the_open_text(self):
        surface = self.open_editor("text")
        plan = surface.plan
        plan._condition_text_font_combo.setFocus()
        self.press_tab(surface.window, back=True)
        self.assertIs(self.app.focusWidget(), plan)
        self.assertTrue(plan._active_inline_text_item().hasFocus())
        QTest.keyClicks(plan.viewport(), "!")
        self.assertEqual(plan._active_inline_text_item().toPlainText(), "New text!")
        self.assertEqual(surface.saved, [])

    def test_tab_leaves_the_editor_again_when_the_text_is_edited_twice(self):
        surface = self.open_editor("text")
        plan = surface.plan
        self.press_tab(surface.window)
        plan.setFocus()
        self.assertTrue(plan._begin_text_annotation_edit("42"))
        self.type_text(plan, "Second text")
        self.press_tab(surface.window)
        self.assertIs(self.app.focusWidget(), surface.after)
        self.assertEqual(
            surface.saved, [("edited", "New text"), ("edited", "Second text")]
        )

    def test_tab_leaves_the_editor_of_a_detached_window(self):
        for back in (False, True):
            with self.subTest(back=back):
                harness = DetachedWindowTextLockTests.window(self)
                plan = harness.plan
                saved = self.record_saves(plan)
                harness.window.show()
                harness.window.activateWindow()
                plan.setFocus()
                self.app.processEvents()
                plan.set_selected_uids({"42"})
                plan._select_text_annotation_label("42")
                DetachedWindowTextLockTests.answer(self, harness, True)
                self.assertTrue(plan._begin_text_annotation_edit("42"))
                self.type_text(plan, "New text")
                self.press_tab(harness.window, back=back)
                focused = self.app.focusWidget()
                self.assertIsNotNone(focused)
                self.assertIsNot(focused, plan)
                self.assertFalse(plan.isAncestorOf(focused))
                self.assertFalse(plan.is_text_annotation_inline_edit_active())
                self.assertEqual(saved, self.SAVED["text"])


if __name__ == "__main__":
    unittest.main()
