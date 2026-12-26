import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import delete

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.dialogs.adjust_images_dialog import (
    AdjustImagesDialog,
    ImageAdjustmentSettings,
)
from ost_visualizer.presentation.texts import (
    ADJUST_IMAGES_DIALOG_MESSAGE_FAILED_TO_SAVE_IMAGE_ADJUSTMENTS,
    ADJUST_IMAGES_DIALOG_TITLE_SAVE_FAILED,
)
from ost_visualizer.presentation.utils.ost_blocking import exec_with_ost_blocking
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class AdjustImagesDialogAsyncLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_adjust_images_waits_for_authoritative_async_save(self):
        callbacks = []
        saved_settings = []
        dialog = AdjustImagesDialog(
            None,
            None,
            0,
            False,
            False,
            False,
            False,
            lambda _settings: self.fail("SQL must not use the synchronous save"),
            save_async_fn=lambda settings, completed: (
                saved_settings.append(settings) or callbacks.append(completed) or True
            ),
        )
        try:
            dialog._flip_x_check.setChecked(True)
            dialog._on_ok()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            self.assertEqual(len(callbacks), 1)
            self.assertEqual(
                saved_settings,
                [ImageAdjustmentSettings(0, True, False, False, False, False)],
            )
            self.assertFalse(dialog._ok_btn.isEnabled())
            self.assertFalse(dialog._flip_x_check.isEnabled())
            dialog.reject()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            callbacks[0](True)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertTrue(dialog._flip_x_check.isEnabled())
            self.assertFalse(dialog._dirty)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_adjust_images_failed_async_save_stays_open_and_restores_controls(self):
        callbacks = []
        dialog = AdjustImagesDialog(
            None,
            None,
            0,
            False,
            False,
            False,
            False,
            lambda _settings: self.fail("SQL must not use the synchronous save"),
            save_async_fn=lambda _settings, completed: (
                callbacks.append(completed) or True
            ),
        )
        try:
            dialog._flip_x_check.setChecked(True)
            with mock.patch(
                "ost_visualizer.presentation.dialogs.adjust_images_dialog.show_warning"
            ) as show_warning:
                dialog._on_ok()
                self.assertFalse(dialog._ok_btn.isEnabled())
                callbacks[0](False)
            show_warning.assert_called_once_with(
                dialog,
                ADJUST_IMAGES_DIALOG_TITLE_SAVE_FAILED,
                ADJUST_IMAGES_DIALOG_MESSAGE_FAILED_TO_SAVE_IMAGE_ADJUSTMENTS,
            )
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            self.assertTrue(dialog._ok_btn.isEnabled())
            self.assertTrue(dialog._flip_x_check.isEnabled())
            self.assertTrue(dialog._dirty)
            self.assertFalse(dialog._accept_after_save)
            self.assertTrue(dialog._apply_btn.isEnabled())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_adjust_images_completion_is_dropped_after_dialog_destruction(self):
        callbacks = []
        dialog = AdjustImagesDialog(
            None,
            None,
            0,
            False,
            False,
            False,
            False,
            lambda _settings: self.fail("SQL must not use the synchronous save"),
            save_async_fn=lambda _settings, completed: (
                callbacks.append(completed) or True
            ),
        )
        dialog._flip_x_check.setChecked(True)
        dialog._on_apply()
        self.assertEqual(len(callbacks), 1)
        delete(dialog)
        with mock.patch(
            "ost_visualizer.presentation.dialogs.adjust_images_dialog.show_warning"
        ) as show_warning:
            callbacks[0](True)
            callbacks[0](False)
        show_warning.assert_not_called()


def _click_indicator(button):
    option = QtWidgets.QStyleOptionButton()
    button.initStyleOption(option)
    element = (
        QtWidgets.QStyle.SubElement.SE_RadioButtonIndicator
        if isinstance(button, QtWidgets.QRadioButton)
        else QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator
    )
    rect = button.style().subElementRect(element, option, button)
    QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton, pos=rect.center())


class AdjustImagesDialogSingleClickOkTests(unittest.TestCase):
    """After any change, one click on the real OK button (or Enter) saves and
    closes the dialog. Before the fix the Access (synchronous) save path saved
    on the first click and closed only on a second one."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, **options):
        saved = []
        if "save_async_fn" not in options:
            options["save_fn"] = lambda settings: saved.append(settings) or True
        else:
            options.setdefault("save_fn", lambda _settings: self.fail("Access save"))
        dialog = AdjustImagesDialog(
            None, None, 0, False, False, False, False, **options
        )
        self.addCleanup(lambda: delete(dialog))
        dialog.show()
        self.app.processEvents()
        return dialog, saved

    def _click_ok(self, dialog):
        QtTest.QTest.mouseClick(dialog._ok_btn, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def _assert_closed_accepted(self, dialog):
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_one_ok_click_saves_and_closes_after_each_kind_of_change(self):
        changes = {
            "rotation radio button": lambda d: _click_indicator(
                d._rotation_buttons[90]
            ),
            "flip horizontally": lambda d: _click_indicator(d._flip_x_check),
            "flip vertically": lambda d: _click_indicator(d._flip_y_check),
            "invert": lambda d: _click_indicator(d._invert_check),
            "bitonal": lambda d: _click_indicator(d._bitonal_check),
            "apply to all pages": lambda d: _click_indicator(d._apply_all_check),
            "keyboard space on a check box": lambda d: (
                d._invert_check.setFocus(),
                QtTest.QTest.keyClick(d._invert_check, QtCore.Qt.Key.Key_Space),
            ),
        }
        expected = {
            "rotation radio button": ImageAdjustmentSettings(
                90, False, False, False, False, False
            ),
            "flip horizontally": ImageAdjustmentSettings(
                0, True, False, False, False, False
            ),
            "flip vertically": ImageAdjustmentSettings(
                0, False, True, False, False, False
            ),
            "invert": ImageAdjustmentSettings(0, False, False, True, False, False),
            "bitonal": ImageAdjustmentSettings(0, False, False, False, True, False),
            "apply to all pages": ImageAdjustmentSettings(
                0, False, False, False, False, True
            ),
            "keyboard space on a check box": ImageAdjustmentSettings(
                0, False, False, True, False, False
            ),
        }
        for name, change in changes.items():
            with self.subTest(control=name):
                dialog, saved = self._dialog()
                change(dialog)
                self.app.processEvents()
                self.assertTrue(dialog._apply_btn.isEnabled())
                self._click_ok(dialog)
                self.assertEqual(saved, [expected[name]])
                self._assert_closed_accepted(dialog)

    def test_enter_saves_and_closes_after_a_change(self):
        dialog, saved = self._dialog()
        _click_indicator(dialog._flip_y_check)
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(
            saved, [ImageAdjustmentSettings(0, False, True, False, False, False)]
        )
        self._assert_closed_accepted(dialog)

    def test_ok_without_a_change_closes_without_saving(self):
        dialog, saved = self._dialog()
        self._click_ok(dialog)
        self.assertEqual(saved, [])
        self._assert_closed_accepted(dialog)

    def test_ok_after_apply_closes_on_the_first_click(self):
        dialog, saved = self._dialog()
        _click_indicator(dialog._invert_check)
        QtTest.QTest.mouseClick(dialog._apply_btn, QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(len(saved), 1)
        self.assertTrue(dialog.isVisible())
        self._click_ok(dialog)
        self.assertEqual(len(saved), 1)
        self._assert_closed_accepted(dialog)

    def test_a_failed_access_save_keeps_the_dialog_open(self):
        dialog = AdjustImagesDialog(
            None, None, 0, False, False, False, False, lambda _settings: False
        )
        self.addCleanup(lambda: delete(dialog))
        dialog.show()
        _click_indicator(dialog._invert_check)
        with mock.patch(
            "ost_visualizer.presentation.dialogs.adjust_images_dialog.show_warning"
        ) as warning:
            self._click_ok(dialog)
        warning.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog._apply_btn.isEnabled())
        self.assertFalse(dialog._accept_after_save)

    def test_an_async_save_that_completes_at_once_closes_on_one_click(self):
        saved = []

        def save_async(settings, completed):
            saved.append(settings)
            completed(True)
            return True

        dialog, _ = self._dialog(save_async_fn=save_async)
        _click_indicator(dialog._bitonal_check)
        self._click_ok(dialog)
        self.assertEqual(len(saved), 1)
        self._assert_closed_accepted(dialog)

    def test_an_async_save_refused_at_once_keeps_the_dialog_open(self):
        dialog, _ = self._dialog(
            save_async_fn=lambda _settings, completed: completed(False) or True
        )
        _click_indicator(dialog._bitonal_check)
        with patch(_WARNING) as warning:
            self._click_ok(dialog)
        warning.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog._apply_btn.isEnabled())

    def test_an_async_save_closes_when_its_completion_arrives(self):
        callbacks = []
        dialog, _ = self._dialog(
            save_async_fn=lambda _settings, completed: (
                callbacks.append(completed) or True
            )
        )
        _click_indicator(dialog._bitonal_check)
        self._click_ok(dialog)
        self.assertTrue(dialog.isVisible())
        callbacks[0](True)
        self.app.processEvents()
        self._assert_closed_accepted(dialog)


_WARNING = "ost_visualizer.presentation.dialogs.adjust_images_dialog.show_warning"


class AdjustImagesDialogStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, *state, **options):
        saved = []
        dialog = AdjustImagesDialog(
            None,
            None,
            *(state or (0, False, False, False, False)),
            lambda settings: saved.append(settings) or True,
            **options,
        )
        self.addCleanup(lambda: delete(dialog))
        dialog.show()
        return dialog, saved

    def _click(self, button):
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def test_the_stored_adjustments_open_unchanged_and_survive_another_change(self):
        for stored, shown in (
            ((90, True, False, False, True), (90, True, False, False, True)),
            ((180, False, True, True, False), (180, False, True, True, False)),
            ((270, True, True, False, False), (270, True, True, False, False)),
            ((-90, False, False, True, True), (270, False, False, True, True)),
            ((450, False, False, False, False), (90, False, False, False, False)),
            ((45, True, False, True, False), (0, True, False, True, False)),
            ((None, False, False, False, False), (0, False, False, False, False)),
        ):
            with self.subTest(stored=stored):
                dialog, saved = self._dialog(*stored)
                self.assertFalse(dialog._apply_btn.isEnabled())
                self.assertFalse(dialog._apply_all_check.isChecked())
                dialog._apply_all_check.setChecked(True)
                self._click(dialog._apply_btn)
                self.assertEqual(saved, [ImageAdjustmentSettings(*shown, True)])
                self.assertFalse(dialog._apply_btn.isEnabled())
                self.assertTrue(dialog.isVisible())

    def test_a_change_taken_back_leaves_nothing_to_apply(self):
        dialog, saved = self._dialog()
        dialog._rotation_buttons[180].setChecked(True)
        self.assertTrue(dialog._apply_btn.isEnabled())
        dialog._rotation_buttons[0].setChecked(True)
        self.assertFalse(dialog._apply_btn.isEnabled())
        self._click(dialog._ok_btn)
        self.assertEqual(saved, [])
        self.assertFalse(dialog.isVisible())

    def test_each_rotation_has_its_own_row_and_name(self):
        dialog, _saved = self._dialog()
        buttons = dialog._rotation_buttons
        self.assertEqual(list(buttons), [0, 90, 270, 180])
        self.assertEqual(buttons[180].text(), "180")
        tops = [button.y() for button in buttons.values()]
        self.assertEqual(tops, sorted(set(tops)))

    def test_cancel_closes_without_saving_the_change(self):
        dialog, saved = self._dialog()
        dialog._invert_check.setChecked(True)
        self._click(dialog._cancel_btn)
        self.assertEqual(saved, [])
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_the_window_x_closes_an_idle_dialog(self):
        dialog, saved = self._dialog()
        self.assertTrue(dialog.close())
        self.assertFalse(dialog.isVisible())
        self.assertEqual(saved, [])

    def test_a_queued_apply_locks_the_dialog_and_leaves_it_open_when_saved(self):
        callbacks = []
        dialog, saved = self._dialog(
            save_async_fn=lambda _settings, completed: (
                callbacks.append(completed) or True
            )
        )
        dialog._invert_check.setChecked(True)
        self._click(dialog._apply_btn)
        controls = (
            *dialog._rotation_buttons.values(),
            dialog._flip_x_check,
            dialog._flip_y_check,
            dialog._invert_check,
            dialog._bitonal_check,
            dialog._apply_all_check,
            dialog._ok_btn,
        )
        dialog.set_interactive(True)
        self.assertFalse(any(control.isEnabled() for control in controls))
        self.assertFalse(dialog._apply_btn.isEnabled())
        self.assertFalse(dialog.close())
        self.assertTrue(dialog.isVisible())
        callbacks[0](True)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(all(control.isEnabled() for control in controls))
        self.assertFalse(dialog._apply_btn.isEnabled())
        self.assertEqual(saved, [])
        dialog._invert_check.setChecked(False)
        self.assertTrue(dialog._apply_btn.isEnabled())

    def test_an_access_apply_is_the_state_the_next_change_is_compared_with(self):
        dialog, saved = self._dialog()
        dialog._invert_check.setChecked(True)
        self._click(dialog._apply_btn)
        dialog._invert_check.setChecked(False)
        self._click(dialog._ok_btn)
        self.assertEqual([settings.invert for settings in saved], [True, False])
        self.assertFalse(dialog.isVisible())

    def test_apply_after_a_failed_ok_keeps_the_dialog_open(self):
        callbacks = []
        dialog, _saved = self._dialog(
            save_async_fn=lambda _settings, completed: (
                callbacks.append(completed) or True
            )
        )
        dialog._invert_check.setChecked(True)
        self._click(dialog._ok_btn)
        with patch(_WARNING):
            callbacks.pop()(False)
        self._click(dialog._apply_btn)
        callbacks.pop()(True)
        self.assertTrue(dialog.isVisible())

    def test_a_save_that_does_not_start_leaves_the_dialog_usable(self):
        def failing(_settings, _completed):
            raise ValueError(_settings)

        for name, save_async in (
            ("refused", lambda _settings, _completed: False),
            ("failing", failing),
        ):
            with self.subTest(save=name):
                dialog, _saved = self._dialog(save_async_fn=save_async)
                dialog._invert_check.setChecked(True)
                if name == "failing":
                    with self.assertRaises(ValueError):
                        dialog._on_ok()
                else:
                    dialog._on_ok()
                self.assertTrue(dialog.isVisible())
                self.assertTrue(dialog._ok_btn.isEnabled())
                self.assertTrue(dialog._apply_btn.isEnabled())
                callbacks = []
                dialog._save_async_fn = (
                    lambda _settings, completed, callbacks=callbacks: (
                        callbacks.append(completed) or True
                    )
                )
                self._click(dialog._apply_btn)
                for close in (dialog.reject, dialog.accept, dialog.close):
                    close()
                    self.assertTrue(dialog.isVisible())
                callbacks.pop()(True)
                self.assertTrue(dialog.isVisible())
                self._click(dialog._cancel_btn)
                self.assertFalse(dialog.isVisible())


class AdjustImagesDialogOstLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _ost_dialog(self, save_async):
        dialog = AdjustImagesDialog(
            None, None, 0, False, False, False, False, Mock(), save_async_fn=save_async
        )
        self.addCleanup(delete, dialog)
        dialog._flip_x_check.setChecked(True)
        return dialog

    def _run_with_ost(self, dialog, steps):
        bus = EventBus()

        def ost(active):
            bus.publish(AppEvents.OST_STATUS_CHANGED, active=active)

        with patch.object(dialog, "exec", side_effect=lambda: steps(ost)):
            exec_with_ost_blocking(dialog, bus)

    def _assert_locked(self, dialog, locked):
        self.assertEqual(
            [widget.isEnabled() for widget in (dialog._ok_btn, dialog._flip_x_check)],
            [not locked] * 2,
        )

    def test_a_save_that_ends_while_on_screen_takeoff_runs_keeps_the_lock(self):
        for success in (True, False):
            with (
                self.subTest(success=success),
                patch(
                    "ost_visualizer.presentation.dialogs.adjust_images_dialog.show_warning"
                ) as warning,
            ):
                callbacks = []
                dialog = self._ost_dialog(
                    lambda _settings, completed, callbacks=callbacks: (
                        callbacks.append(completed) or True
                    )
                )

                def steps(ost, dialog=dialog, callbacks=callbacks, success=success):
                    dialog._apply_btn.click()
                    ost(True)
                    callbacks.pop()(success)
                    self._assert_locked(dialog, True)
                    self.assertFalse(dialog._apply_btn.isEnabled())
                    ost(False)
                    self._assert_locked(dialog, False)
                    self.assertIs(dialog._apply_btn.isEnabled(), not success)

                self._run_with_ost(dialog, steps)
                self.assertEqual(warning.call_count, 0 if success else 1)

    def test_a_save_that_does_not_start_while_on_screen_takeoff_runs_keeps_the_lock(
        self,
    ):
        for error in (None, OSError):
            with self.subTest(error=error):
                pending = {}

                def save_async(_settings, _completed, pending=pending, error=error):
                    pending["ost"](True)
                    if error is not None:
                        raise error
                    return False

                dialog = self._ost_dialog(save_async)

                def steps(ost, dialog=dialog, pending=pending, error=error):
                    pending["ost"] = ost
                    if error is None:
                        dialog._on_apply()
                    else:
                        with self.assertRaises(error):
                            dialog._on_apply()
                    self._assert_locked(dialog, True)
                    ost(False)
                    self._assert_locked(dialog, False)

                self._run_with_ost(dialog, steps)

    def test_on_screen_takeoff_that_ends_during_a_save_leaves_the_save_lock(self):
        callbacks = []
        dialog = self._ost_dialog(
            lambda _settings, completed: callbacks.append(completed) or True
        )

        def steps(ost):
            dialog._apply_btn.click()
            ost(True)
            ost(False)
            self._assert_locked(dialog, True)
            callbacks.pop()(True)
            self._assert_locked(dialog, False)

        self._run_with_ost(dialog, steps)


class AdjustImagesDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = AdjustImagesDialog(None, None, 0, False, False, False, False, Mock())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(self, dialog, "Adjust Images", [])
