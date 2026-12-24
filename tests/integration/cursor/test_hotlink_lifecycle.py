import functools
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

import tests.integration.cursor.test_dialog_cursor_ownership as cursor_fixture
import tests.integration.placement.test_annotation_keyboard as plan_fixture
import tests.presentation.handlers.test_plan_view_action_handler as action_fixture
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.dialogs.select_named_view_dialog import (
    SelectNamedViewDialog,
)
from ost_visualizer.presentation.modes.cursor import (
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_SELECT,
)
from ost_visualizer.presentation.utils import windows
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.integration.cursor.cursor_trace_support import NativeCursor


def _injected_initialization_failure() -> RuntimeError:
    return RuntimeError("injected initialization failure")


class _DeactivationWatch(QtCore.QObject):
    """Count how often a window lost its activation to another window."""

    def __init__(self, window):
        super().__init__(window)
        self.count = 0
        window.installEventFilter(self)

    def eventFilter(self, _watched, event):
        if event.type() == QtCore.QEvent.Type.WindowDeactivate:
            self.count += 1
        return False


class HotlinkCursorLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.host_fixture = cursor_fixture.DialogCursorOwnershipTests()
        self.host_fixture.app = self.app
        self.host_fixture.setUp()
        self.addCleanup(self.host_fixture.tearDown)
        self.qt_errors = []
        hook = patch(
            "sys.excepthook", side_effect=lambda *args: self.qt_errors.append(args)
        )
        hook.start()
        self.addCleanup(hook.stop)
        self.addCleanup(lambda: self.assertEqual(self.qt_errors, []))

    def _workflow(self):
        host = self.host_fixture._host()
        window, tabs, _projects, _text, _button = host
        plan = plan_fixture.TakeoffPlanView(
            color_service=plan_fixture.FakeColorService(),
            rendering_service=plan_fixture.FakeRenderingService(),
            load_coordinator=plan_fixture.FakeLoadCoordinator(),
            takeoff_renderer=plan_fixture.FakeTakeoffRenderer(),
            annotation_renderer=plan_fixture.FakeAnnotationRenderer(),
            linear_geometry=plan_fixture.FakeLinearGeometry(),
        )
        tabs.addTab(plan, "Plan")
        window.move(
            self.app.primaryScreen().availableGeometry().center()
            - window.rect().center()
        )
        plan.set_editing_enabled(True)
        plan.set_selection_enabled(True)
        plan._current_bid_page_uid = "p1"
        plan.setSceneRect(0, 0, 2000, 2000)
        data = action_fixture.FakeProjectData()
        data.annotations = [action_fixture._named_view_annotation("nv1", "Lobby")]
        writer = action_fixture.FakeAnnotationWriteService()
        undo = action_fixture.FakeUndoService()
        handler = action_fixture.PlanViewActionHandler(
            plan_view=plan,
            ui_state_manager=action_fixture.FakeUiState(),
            project_data_svc=data,
            project_write_svc=action_fixture.FakeWriteService(),
            annotation_write_svc=writer,
            settings_bar=action_fixture.FakeSettingsBar(),
            undo_svc=undo,
            event_bus=action_fixture.FakeEventBus(),
            deferred_persistence_manager=action_fixture.FakeDeferredPersistence(),
            ui_access_manager=action_fixture.FakeAccess(
                {action_fixture.Feature.PLACE_ANNOTATIONS}
            ),
        )
        plan.hotlink_placement_requested.connect(handler.on_hotlink_placement_requested)
        return host, plan, handler, writer, undo

    def _picker_factory(self, plan, ending, dialogs):
        def create(choices, parent=None):
            # The historical fix must cancel the real Plan before construction,
            # not merely emit a request to an external cursor controller.
            self.assertEqual(plan._cursor_mode, CURSOR_MODE_SELECT)
            self.assertIsNone(plan._annotation_place_type)
            time.sleep(0.025)
            dialog = SelectNamedViewDialog(choices, parent)
            dialogs.append(dialog)
            self.assertIsNone(dialog.windowHandle())
            self.assertFalse(
                dialog.windowFlags()
                & (
                    QtCore.Qt.WindowType.WindowMinimizeButtonHint
                    | QtCore.Qt.WindowType.WindowMaximizeButtonHint
                )
            )
            if ending == "save":
                callback = dialog.accept
            elif ending == "new":
                dialog._new_radio.setChecked(True)
                callback = dialog.accept
            elif ending == "destroy":
                callback = dialog.deleteLater
            elif ending == "destroy_owner":
                callback = plan.deleteLater
            else:
                callback = dialog.reject
            QtCore.QTimer.singleShot(20, dialog, callback)
            return dialog

        return create

    def test_real_plan_click_save_cancel_repeat_and_history(self):
        host, plan, _handler, writer, undo = self._workflow()
        window, tabs, projects, text, button = host
        tabs.setCurrentWidget(plan)
        self.app.processEvents()
        for index, ending in enumerate(("save", "cancel", "save", "cancel", "new")):
            with self.subTest(ending=ending):
                writer.next_uids = [f"hotlink-{index}"]
                dialogs = []
                previous_writes = len(writer.insert_calls)
                deletes_before = list(writer.delete_calls)
                self.assertTrue(plan.activate_annotation_placement("hotlink"))
                with patch.object(
                    action_fixture.handler_module,
                    "SelectNamedViewDialog",
                    self._picker_factory(plan, ending, dialogs),
                ):
                    QTest.mouseClick(
                        plan.viewport(),
                        QtCore.Qt.MouseButton.LeftButton,
                        pos=QtCore.QPoint(100, 100),
                    )
                self.assertEqual(len(dialogs), 1)
                self.assertEqual(
                    len(writer.insert_calls), previous_writes + (ending == "save")
                )
                if ending == "save":
                    self.assertEqual(plan._annotation_place_type, "hotlink")
                    spec = writer.insert_calls[-1][2][0]
                    self.assertEqual(spec.properties, {"BidPageViewUID": "nv1"})
                    self.assertEqual(spec.page_uid, "p1")
                    self.assertEqual(writer.delete_calls, deletes_before)
                    # Undo deletes exactly the Hotlink this click inserted and redo
                    # inserts it again with the same stored properties.
                    self.assertTrue(undo.undo())
                    self.assertEqual(
                        writer.delete_calls,
                        [
                            *deletes_before,
                            ("bid.mdb", [(f"hotlink-{index}", "hotlink")], False),
                        ],
                    )
                    self.assertEqual(len(writer.insert_calls), previous_writes + 1)
                    self.assertTrue(undo.redo())
                    self.assertEqual(len(writer.insert_calls), previous_writes + 2)
                    self.assertEqual(
                        writer.insert_calls[-1][2][0].properties, spec.properties
                    )
                    self.assertEqual(writer.insert_calls[-1][2][0].page_uid, "p1")
                elif ending == "new":
                    self.assertEqual(plan._annotation_place_type, "namedview")
                else:
                    self.assertEqual(plan._cursor_mode, CURSOR_MODE_ANNOTATION_PLACE)
                    self.assertEqual(plan._annotation_place_type, "hotlink")
                self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
                self.assertFalse(isValid(dialogs[0]))
                self.host_fixture._assert_no_promotion(
                    (window, tabs, projects, text, button, plan)
                )
                self.assertEqual(
                    button.cursor().shape(), QtCore.Qt.CursorShape.ArrowCursor
                )

    def test_destroyed_picker_or_owner_drops_completion_without_write(self):
        for ending in ("destroy", "destroy_owner"):
            with self.subTest(ending=ending):
                host, plan, handler, writer, undo = self._workflow()
                plan.activate_annotation_placement("hotlink")
                dialogs = []
                with patch.object(
                    action_fixture.handler_module,
                    "SelectNamedViewDialog",
                    self._picker_factory(plan, ending, dialogs),
                ):
                    handler.on_hotlink_placement_requested([10, 20], "p1")
                self.assertEqual(writer.insert_calls, [])
                self.assertEqual(undo.count, 0)
                self.assertFalse(isValid(dialogs[0]))
                self.host_fixture._assert_no_promotion(host)

    def test_bid_switched_while_picker_open_drops_completion_without_write(self):
        # Positive control: the same accepted pick writes in
        # test_real_plan_click_save_cancel_repeat_and_history, so only the bid
        # switch can explain the missing write here.
        host, plan, handler, writer, undo = self._workflow()
        plan.activate_annotation_placement("hotlink")
        dialogs = []
        create = self._picker_factory(plan, "save", dialogs)
        other_bid = BidRef("bid.mdb", "8")

        def create_then_switch_bid(choices, parent=None):
            dialog = create(choices, parent)
            handler._ui_state.get_selected_bid_ref = lambda: other_bid
            return dialog

        with patch.object(
            action_fixture.handler_module,
            "SelectNamedViewDialog",
            create_then_switch_bid,
        ):
            handler.on_hotlink_placement_requested([10, 20], "p1")
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(writer.insert_calls, [])
        self.assertEqual(undo.count, 0)
        self.assertEqual(plan._cursor_mode, CURSOR_MODE_SELECT)
        self.host_fixture._assert_no_promotion(host)

    def test_initialization_exception_leaves_selection_mode_and_no_native_promotion(
        self,
    ):
        host, plan, handler, writer, undo = self._workflow()
        plan.activate_annotation_placement("hotlink")

        def fail_build(_dialog):
            raise _injected_initialization_failure()

        with (
            patch.object(
                SelectNamedViewDialog,
                "_build_ui",
                fail_build,
            ),
            self.assertRaisesRegex(RuntimeError, "injected initialization failure"),
        ):
            handler.on_hotlink_placement_requested([10, 20], "p1")
        self.assertEqual(plan._cursor_mode, CURSOR_MODE_SELECT)
        self.assertIsNone(plan._annotation_place_type)
        self.assertEqual(writer.insert_calls, [])
        self.assertEqual(undo.count, 0)
        self.host_fixture._assert_no_promotion((*host, plan))

    @skips.requires_native_windows_qt
    def test_native_current_picker_does_not_leak(self):
        self._native_cycles(reconstruct_legacy=False)

    @skips.requires_native_windows_qt
    def test_native_legacy_helper_reproduces_despite_placement_cancellation(self):
        # Keep deliberate cursor corruption in its own process, separate from
        # current-workflow assertions and other Qt tests.
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from tests.integration.cursor.test_hotlink_lifecycle import HotlinkCursorLifecycleTests as T; "
                    "T.setUpClass(); t=T(); t.setUp(); "
                    "t._native_cycles(reconstruct_legacy=True); "
                    "raise SystemExit(not t.doCleanups())"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            env=isolated_child_environment(self, QT_QPA_PLATFORM="windows"),
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _hover(self, native, widget, accept=lambda _handle: True):
        # A newly activated tab may still have its hidden-page geometry.
        self.app.processEvents()
        return self._settle(native, widget, accept)

    def _settle(self, native, widget, accept):
        handle = native.hover(widget, accept)
        if isValid(widget):
            self.host_fixture.trace.record(widget, "hotlink-native-hover")
        self.assertIsNone(
            native.covering_process(), "another window covers the test window"
        )
        self.assertIsNone(self.app.overrideCursor())
        return handle

    def _hover_rename_editor(self, native, projects, button, activation):
        # Qt commits and closes an inline editor when its window loses the
        # activation, for example because the person at the desktop clicks
        # another program. Only such a recorded loss opens the editor again.
        def is_open(editor):
            return isValid(editor) and editor.isVisible()

        for _attempt in range(3):
            losses = activation.count
            projects.schedule_rename("project-1", "C:/jobs/test.mdb")
            QTest.qWait(30)
            editor = projects.top_tree.viewport().focusWidget()
            if isinstance(editor, QtWidgets.QLineEdit):
                self._hover(native, button)
                self.app.processEvents()
                if is_open(editor):
                    handle = self._settle(
                        native,
                        editor,
                        lambda handle, *, editor=editor: (
                            handle == native.ibeam or not is_open(editor)
                        ),
                    )
                    if is_open(editor):
                        return handle
            self.assertGreater(
                activation.count,
                losses,
                "the rename editor closed while its window stayed active",
            )
        return self.fail("the test window lost its activation in every attempt")

    def _native_cycles(self, *, reconstruct_legacy):
        native = NativeCursor()
        hover = functools.partial(self._hover, native)
        arrow = native.arrow
        ibeam = native.ibeam

        safe_native_update = windows._remove_windows_style_bits

        def legacy_native_update(widget, bits):
            # Reconstruct the shared helper used even AFTER the old Hotlink
            # placement fix. Never install this behavior in production.
            widget.winId()
            safe_native_update(widget, bits)

        style_names = QtWidgets.QStyleFactory.keys()
        available = {name.lower(): name for name in style_names}
        for style in ("fusion", "windowsvista", "windows11"):
            if style not in available:
                continue
            for legacy in (reconstruct_legacy,):
                with self.subTest(style=style, legacy=legacy):
                    self.app.setStyle(available[style])
                    host, plan, handler, _writer, _undo = self._workflow()
                    window, tabs, projects, text, button = host
                    activation = _DeactivationWatch(window)
                    QTest.qWait(150)
                    for ending in (
                        ("cancel",) if legacy else ("cancel", "save", "cancel", "save")
                    ):
                        plan.activate_annotation_placement("hotlink")
                        tabs.setCurrentWidget(projects)
                        self.assertEqual(
                            self._hover_rename_editor(
                                native, projects, button, activation
                            ),
                            ibeam,
                            (
                                ending,
                                self.app.widgetAt(QtGui.QCursor.pos()),
                                list(self.host_fixture.trace.records),
                            ),
                        )

                        def create(choices, parent=None, *, ending=ending, plan=plan):
                            self.assertEqual(plan._cursor_mode, CURSOR_MODE_SELECT)
                            time.sleep(0.025)
                            dialog = SelectNamedViewDialog(choices, parent)
                            QtCore.QTimer.singleShot(
                                30,
                                dialog,
                                dialog.accept if ending == "save" else dialog.reject,
                            )
                            return dialog

                        with (
                            patch.object(
                                windows,
                                "_remove_windows_style_bits",
                                legacy_native_update if legacy else safe_native_update,
                            ),
                            patch.object(
                                action_fixture.handler_module,
                                "SelectNamedViewDialog",
                                create,
                            ),
                        ):
                            handler.on_hotlink_placement_requested([10, 20], "p1")
                        self.app.sendPostedEvents(
                            None, QtCore.QEvent.Type.DeferredDelete
                        )
                        self.assertEqual(
                            button.cursor().shape(), QtCore.Qt.CursorShape.ArrowCursor
                        )
                        expected = ibeam if legacy else arrow
                        self.assertEqual(
                            hover(
                                button,
                                lambda handle, *, expected=expected: handle == expected,
                            ),
                            expected,
                            list(self.host_fixture.trace.records),
                        )
                        self.assertEqual(
                            button.testAttribute(
                                QtCore.Qt.WidgetAttribute.WA_NativeWindow
                            ),
                            legacy,
                        )
                        if not legacy:

                            def is_arrow(handle):
                                return handle == arrow

                            self.assertEqual(
                                hover(projects.top_tree.viewport(), is_arrow), arrow
                            )
                            self.assertEqual(hover(tabs.tabBar(), is_arrow), arrow)
                            tabs.setCurrentIndex(1)
                            self.assertEqual(
                                hover(text, lambda handle: handle == ibeam), ibeam
                            )
                            button.setFocus()
                            self.assertEqual(hover(button, is_arrow), arrow)
                            tabs.setCurrentWidget(plan)
                            self.assertNotEqual(
                                hover(plan.viewport(), lambda handle: handle != ibeam),
                                ibeam,
                            )
                            # Saving enters Named View placement; cancelling returns to
                            # Hotlink placement. Either way the placement tool stays armed.
                            self.assertEqual(
                                plan._cursor_mode, CURSOR_MODE_ANNOTATION_PLACE
                            )
                            if ending != "save":
                                self.assertEqual(plan._annotation_place_type, "hotlink")
                    window.close()
                    delete(window)
