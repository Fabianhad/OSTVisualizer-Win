import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import delete

from ost_visualizer.presentation.dialogs.adjust_images_dialog import (
    AdjustImagesDialog,
    ImageAdjustmentSettings,
)
from ost_visualizer.presentation.texts import (
    ADJUST_IMAGES_DIALOG_MESSAGE_FAILED_TO_SAVE_IMAGE_ADJUSTMENTS,
    ADJUST_IMAGES_DIALOG_TITLE_SAVE_FAILED,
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
