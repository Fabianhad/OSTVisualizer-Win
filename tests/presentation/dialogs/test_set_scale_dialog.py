import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.page_write_errors import PageScaleRangeError
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.dialogs.set_scale_dialog import (
    ScaleSettings,
    SetScaleDialog,
)
from ost_visualizer.presentation.texts import (
    SET_SCALE_DIALOG_MESSAGE_CUSTOM_SCALE_VALUES_CANNOT_BE_EMPTY,
    SET_SCALE_DIALOG_MESSAGE_CUSTOM_SCALE_VALUES_MUST_BE_POSITIVE,
    SET_SCALE_DIALOG_MESSAGE_FAILED_TO_SAVE_PAGE_SCALE,
    SET_SCALE_DIALOG_MESSAGE_SELECT_A_PREDEFINED_SCALE,
    SET_SCALE_DIALOG_MESSAGE_THE_FIRST_CUSTOM_SCALE_VALUE_IS_NOT,
    SET_SCALE_DIALOG_MESSAGE_THE_SECOND_CUSTOM_SCALE_VALUE_IS_NOT,
    SET_SCALE_DIALOG_TITLE_INVALID_SCALE,
    SET_SCALE_DIALOG_TITLE_SAVE_FAILED,
)
from ost_visualizer.presentation.utils.ost_blocking import exec_with_ost_blocking
from ost_visualizer.presentation.utils.scales import SCALES_BY_STYLE
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class SetScaleDialogAsyncLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_set_scale_failure_restores_interactive_retry(self):
        callbacks = []
        saved_settings = []
        dialog = SetScaleDialog(
            None,
            None,
            1.0,
            48.0,
            lambda _settings: self.fail("SQL must not use the synchronous save"),
            save_async_fn=lambda settings, completed: (
                saved_settings.append(settings) or callbacks.append(completed) or True
            ),
        )
        try:
            dialog._custom_radio.setChecked(True)
            dialog._custom_factor2_edit.setText("96")
            dialog._on_apply()
            self.assertFalse(dialog._ok_btn.isEnabled())
            self.assertFalse(dialog._custom_factor2_edit.isEnabled())
            with patch(
                "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
            ) as show_warning:
                callbacks[0](False)
            show_warning.assert_called_once_with(
                dialog,
                SET_SCALE_DIALOG_TITLE_SAVE_FAILED,
                SET_SCALE_DIALOG_MESSAGE_FAILED_TO_SAVE_PAGE_SCALE,
            )
            self.assertTrue(dialog._ok_btn.isEnabled())
            self.assertTrue(dialog._custom_factor2_edit.isEnabled())
            self.assertTrue(dialog._apply_btn.isEnabled())
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            dialog._on_ok()
            self.assertEqual(len(callbacks), 2)
            self.assertEqual(saved_settings[0], saved_settings[1])
            self.assertEqual(saved_settings[1], ScaleSettings(1.0, 96.0, False))
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            callbacks[1](True)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_set_scale_completion_is_dropped_after_dialog_destruction(self):
        callbacks = []
        dialog = SetScaleDialog(
            None,
            None,
            1.0,
            48.0,
            lambda _settings: self.fail("SQL must not use the synchronous save"),
            save_async_fn=lambda _settings, completed: (
                callbacks.append(completed) or True
            ),
        )
        dialog._custom_radio.setChecked(True)
        dialog._custom_factor2_edit.setText("96")
        dialog._on_apply()
        self.assertEqual(len(callbacks), 1)
        delete(dialog)
        with patch(
            "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
        ) as show_warning:
            callbacks[0](True)
            callbacks[0](False)
        show_warning.assert_not_called()


class SetScaleDialogCustomValueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, sf1, sf2, saved):
        dialog = SetScaleDialog(None, None, sf1, sf2, lambda s: saved.append(s) or True)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_a_value_that_is_not_finite_is_refused_as_not_a_valid_number(self):
        for text in ("nan", "inf", "-nan", "1e999", "Infinity"):
            with self.subTest(text=text):
                saved = []
                dialog = self._dialog(1.0, 48.0, saved)
                dialog._custom_radio.setChecked(True)
                dialog._custom_factor2_edit.setText(text)
                with patch(
                    "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
                ) as show_warning:
                    dialog._on_apply()
                self.assertEqual(saved, [])
                show_warning.assert_called_once_with(
                    dialog,
                    SET_SCALE_DIALOG_TITLE_INVALID_SCALE,
                    SET_SCALE_DIALOG_MESSAGE_THE_SECOND_CUSTOM_SCALE_VALUE_IS_NOT.format(
                        entered_value=text
                    ),
                    validation=True,
                )

    def test_custom_fields_show_the_stored_value_at_full_precision(self):
        for sf2, shown in (
            (1234567.0, "1234567"),
            (48.0, "48"),
            (12.0000001, "12.0000001"),
            (0.1, "0.1"),
            (1e20, "1e+20"),
            (1 / 3, "0.3333333333333333"),
            (123456.789012345, "123456.789012345"),
        ):
            with self.subTest(sf2=sf2):
                dialog = self._dialog(1.0, sf2, [])
                self.assertEqual(dialog._custom_factor2_edit.text(), shown)
                self.assertEqual(float(dialog._custom_factor2_edit.text()), sf2)

    def test_the_large_detail_and_site_scales_are_offered_shown_and_stored(self):
        for style, ratio, label in (
            (1, (6.0, 12.0), '6" = 1\' 0"'),
            (1, (12.0, 12.0), '12" = 1\' 0"'),
            (2, (1.0, 2400.0), '1" = 200\' 0"'),
        ):
            with self.subTest(label):
                stored = self._dialog(*ratio, [])
                self.assertTrue(stored._predefined_radio.isChecked())
                self.assertEqual(stored._style_combo.currentData(), style)
                self.assertEqual(stored._predefined_combo.currentText(), label)
                saved = []
                dialog = self._dialog(1.0, 48.0, saved)
                dialog._style_combo.setCurrentIndex(dialog._style_combo.findData(style))
                dialog._predefined_radio.setChecked(True)
                dialog._predefined_combo.setCurrentText(label)
                dialog._on_apply()
                self.assertEqual(saved, [ScaleSettings(*ratio, False)])

    def test_ticking_only_apply_to_all_pages_resaves_the_exact_stored_scale(self):
        saved = []
        dialog = self._dialog(1.0, 1234567.0, saved)
        self.assertTrue(dialog._custom_radio.isChecked())
        dialog._apply_all_check.setChecked(True)
        dialog._on_apply()
        self.assertEqual(saved, [ScaleSettings(1.0, 1234567.0, True)])


_WARNING = "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"


class SetScaleDialogChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, sf1, sf2, saved, **options):
        dialog = SetScaleDialog(
            None, None, sf1, sf2, lambda s: saved.append(s) or True, **options
        )
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_each_stored_predefined_scale_opens_as_that_scale(self):
        for style_id, scales in SCALES_BY_STYLE.items():
            for sf1, sf2, _label in scales:
                with self.subTest(style=style_id, sf1=sf1, sf2=sf2):
                    dialog = self._dialog(sf1, sf2, [])
                    self.assertTrue(dialog._predefined_radio.isChecked())
                    self.assertEqual(dialog._predefined_combo.currentData(), (sf1, sf2))
                    self.assertFalse(dialog._custom_factor2_edit.isEnabled())
                    self.assertTrue(dialog._predefined_combo.isEnabled())
                    self.assertIn(
                        (sf1, sf2),
                        [
                            scale[:2]
                            for scale in SCALES_BY_STYLE[
                                dialog._style_combo.currentData()
                            ]
                        ],
                    )
                    self.assertFalse(dialog._apply_btn.isEnabled())

    def test_a_chosen_predefined_scale_of_another_style_is_saved(self):
        for style_id, scales in SCALES_BY_STYLE.items():
            with self.subTest(style=style_id):
                saved = []
                dialog = self._dialog(1.0, 1234567.0, saved)
                combo = dialog._style_combo
                other = next(s for s in SCALES_BY_STYLE if s != style_id)
                combo.setCurrentIndex(combo.findData(other))
                combo.setCurrentIndex(combo.findData(style_id))
                self.assertTrue(dialog._predefined_radio.isChecked())
                self.assertTrue(dialog._predefined_combo.isEnabled())
                self.assertEqual(
                    [
                        dialog._predefined_combo.itemText(index)
                        for index in range(dialog._predefined_combo.count())
                    ],
                    [label for _sf1, _sf2, label in scales],
                )
                dialog._predefined_combo.setCurrentIndex(len(scales) - 1)
                self.assertTrue(dialog._apply_btn.isEnabled())
                dialog._apply_btn.click()
                sf1, sf2, _label = scales[-1]
                self.assertEqual(saved, [ScaleSettings(sf1, sf2, False)])
                self.assertFalse(dialog._apply_btn.isEnabled())

    def test_another_style_keeps_the_chosen_scale_when_it_offers_it_too(self):
        dialog = self._dialog(1.0, 1.0, [])
        combo = dialog._style_combo
        self.assertEqual(dialog._predefined_combo.currentText(), '1" = 1"')
        combo.setCurrentIndex(combo.findData(3))
        self.assertEqual(dialog._predefined_combo.currentText(), "1 : 1")
        combo.setCurrentIndex(combo.findData(1))
        self.assertEqual(dialog._predefined_combo.currentIndex(), 0)

    def test_a_typed_value_that_cannot_be_a_scale_is_refused_with_its_reason(self):
        empty = SET_SCALE_DIALOG_MESSAGE_CUSTOM_SCALE_VALUES_CANNOT_BE_EMPTY
        positive = SET_SCALE_DIALOG_MESSAGE_CUSTOM_SCALE_VALUES_MUST_BE_POSITIVE
        first = SET_SCALE_DIALOG_MESSAGE_THE_FIRST_CUSTOM_SCALE_VALUE_IS_NOT
        for typed, message in (
            ((" ", "96"), empty),
            (("", ""), empty),
            (("1", ""), empty),
            (("0", "96"), positive),
            (("1", "-96"), positive),
            (("x", "96"), first.format(entered_value="x")),
        ):
            with self.subTest(typed=typed):
                saved = []
                dialog = self._dialog(1.0, 48.0, saved)
                dialog._custom_radio.setChecked(True)
                dialog._custom_factor1_edit.setText(typed[0])
                dialog._custom_factor2_edit.setText(typed[1])
                with patch(_WARNING) as warning:
                    dialog._ok_btn.click()
                warning.assert_called_once_with(
                    dialog,
                    SET_SCALE_DIALOG_TITLE_INVALID_SCALE,
                    message,
                    validation=True,
                )
                self.assertEqual(saved, [])
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
                self.assertTrue(dialog._apply_btn.isEnabled())

    def test_a_page_without_a_scale_opens_as_one_to_one(self):
        for missing in (0, None):
            with self.subTest(missing=missing):
                dialog = self._dialog(missing, missing, [])
                self.assertEqual(
                    (
                        dialog._custom_factor1_edit.text(),
                        dialog._custom_factor2_edit.text(),
                    ),
                    ("1", "1"),
                )

    def test_each_single_change_can_be_saved_and_taken_back(self):
        sf1, sf2, _label = SCALES_BY_STYLE[1][0]
        other = SCALES_BY_STYLE[1][1]
        style = SCALES_BY_STYLE[2][0]

        def choose_scale(dialog, back):
            dialog._predefined_combo.setCurrentIndex(0 if back else 1)

        def choose_style(dialog, back):
            combo = dialog._style_combo
            combo.setCurrentIndex(combo.findData(1 if back else 2))

        for start, change, expected in (
            ((sf1, sf2), choose_scale, other[:2]),
            ((sf1, sf2), choose_style, style[:2]),
            (
                (1.0, 1234567.0),
                lambda dialog, back: dialog._custom_factor1_edit.setText(
                    "1" if back else "2"
                ),
                (2.0, 1234567.0),
            ),
            (
                (1.0, 1234567.0),
                lambda dialog, back: dialog._custom_factor2_edit.setText(
                    "1234567" if back else "7654321"
                ),
                (1.0, 7654321.0),
            ),
        ):
            with self.subTest(expected=expected):
                saved = []
                dialog = self._dialog(*start, saved)
                change(dialog, back=False)
                self.assertTrue(dialog._apply_btn.isEnabled())
                change(dialog, back=True)
                self.assertFalse(dialog._apply_btn.isEnabled())
                change(dialog, back=False)
                dialog._apply_btn.click()
                self.assertEqual(saved, [ScaleSettings(*expected, False)])

    def test_only_the_fields_of_the_chosen_mode_can_be_used(self):
        dialog = self._dialog(1.0, 1234567.0, [])
        fields = (
            dialog._predefined_combo,
            dialog._custom_factor1_edit,
            dialog._custom_factor2_edit,
        )

        def enabled():
            return [field.isEnabled() for field in fields]

        self.assertEqual(enabled(), [False, True, True])
        dialog._predefined_radio.click()
        self.assertEqual(enabled(), [True, False, False])
        dialog.set_interactive(False)
        self.assertEqual(enabled(), [False, False, False])
        dialog.set_interactive(True)
        self.assertEqual(enabled(), [True, False, False])
        dialog._custom_radio.click()
        dialog.set_interactive(False)
        self.assertEqual(enabled(), [False, False, False])

    def test_no_chosen_predefined_scale_is_refused(self):
        saved = []
        dialog = self._dialog(1.0, 48.0, saved)
        dialog._predefined_radio.setChecked(True)
        dialog._predefined_combo.setCurrentIndex(-1)
        with patch(_WARNING) as warning:
            dialog._apply_btn.click()
        warning.assert_called_once_with(
            dialog,
            SET_SCALE_DIALOG_TITLE_INVALID_SCALE,
            SET_SCALE_DIALOG_MESSAGE_SELECT_A_PREDEFINED_SCALE,
            validation=True,
        )
        self.assertEqual(saved, [])

    def test_ok_without_a_change_closes_without_saving_and_cancel_rejects(self):
        for button, result in (
            ("_ok_btn", QtWidgets.QDialog.DialogCode.Accepted),
            ("_cancel_btn", QtWidgets.QDialog.DialogCode.Rejected),
        ):
            with self.subTest(button=button):
                saved = []
                dialog = self._dialog(1.0, 48.0, saved)
                dialog.show()
                if button == "_cancel_btn":
                    dialog._apply_all_check.setChecked(True)
                getattr(dialog, button).click()
                self.assertFalse(dialog.isVisible())
                self.assertEqual(dialog.result(), result)
                self.assertEqual(saved, [])

    def test_a_failed_access_save_shows_why_and_keeps_the_dialog_open(self):
        def out_of_range(_settings):
            raise PageScaleRangeError

        for save, message, options in (
            (
                lambda _settings: False,
                SET_SCALE_DIALOG_MESSAGE_FAILED_TO_SAVE_PAGE_SCALE,
                {},
            ),
            (out_of_range, str(PageScaleRangeError()), {"validation": True}),
        ):
            for button in ("_apply_btn", "_ok_btn"):
                with self.subTest(message=message, button=button):
                    dialog = SetScaleDialog(None, None, 1.0, 48.0, save)
                    self.addCleanup(dialog.deleteLater)
                    dialog._apply_all_check.setChecked(True)
                    dialog.show()
                    with patch(_WARNING) as warning:
                        getattr(dialog, button).click()
                    warning.assert_called_once_with(
                        dialog, SET_SCALE_DIALOG_TITLE_SAVE_FAILED, message, **options
                    )
                    self.assertTrue(dialog.isVisible())
                    self.assertTrue(dialog._apply_btn.isEnabled())

    def test_one_ok_click_saves_an_access_scale_and_closes(self):
        saved = []
        dialog = self._dialog(1.0, 48.0, saved)
        dialog.show()
        dialog._custom_radio.setChecked(True)
        dialog._custom_factor2_edit.setText("96")
        dialog._ok_btn.click()
        self.assertEqual(saved, [ScaleSettings(1.0, 96.0, False)])
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_switching_only_the_scale_mode_is_saved_with_ok(self):
        first = SCALES_BY_STYLE[1][0][:2]
        for stored, radio, expected in (
            (first, "_custom_radio", first),
            ((1.0, 1234567.0), "_predefined_radio", first),
        ):
            with self.subTest(radio=radio):
                saved = []
                dialog = self._dialog(*stored, saved)
                getattr(dialog, radio).click()
                self.assertTrue(dialog._apply_btn.isEnabled())
                dialog._ok_btn.click()
                self.assertEqual(saved, [ScaleSettings(*expected, False)])

    def test_the_first_access_scale_can_be_saved_again_after_apply(self):
        saved = []
        dialog = self._dialog(1.0, 1234567.0, saved)
        dialog._custom_factor2_edit.setText("96")
        dialog._apply_btn.click()
        dialog._custom_factor2_edit.setText("1234567")
        dialog._ok_btn.click()
        self.assertEqual([item.scale_factor2 for item in saved], [96.0, 1234567.0])

    def test_a_custom_scale_opens_with_the_first_scale_style(self):
        dialog = self._dialog(1.0, 1234567.0, [])
        self.assertEqual(dialog._style_combo.currentData(), 1)
        self.assertEqual(dialog._predefined_combo.itemText(0), SCALES_BY_STYLE[1][0][2])

    def test_a_refused_value_gets_the_cursor(self):
        for refused in ("", "x", "0"):
            for index in range(2):
                with self.subTest(refused=refused, index=index), patch(_WARNING):
                    dialog = self._dialog(1.0, 1234567.0, [])
                    dialog.show()
                    fields = (dialog._custom_factor1_edit, dialog._custom_factor2_edit)
                    fields[index].setText(refused)
                    dialog._ok_btn.setFocus()
                    dialog._ok_btn.click()
                    self.assertIs(dialog.focusWidget(), fields[index])


class SetScaleDialogQueuedSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, save_async):
        dialog = SetScaleDialog(
            None,
            None,
            1.0,
            48.0,
            lambda _settings: self.fail("SQL must not use the synchronous save"),
            save_async_fn=save_async,
        )
        self.addCleanup(dialog.deleteLater)
        dialog._custom_radio.setChecked(True)
        dialog._custom_factor2_edit.setText("96")
        dialog.show()
        return dialog

    def test_the_dialog_stays_open_until_the_queued_save_answers(self):
        callbacks = []
        dialog = self._dialog(
            lambda _settings, completed: callbacks.append(completed) or True
        )
        dialog._apply_btn.click()
        self.assertFalse(dialog._apply_btn.isEnabled())
        for close in (dialog.reject, dialog.close, dialog.accept):
            close()
            self.assertTrue(dialog.isVisible())
        dialog.set_interactive(True)
        self.assertFalse(dialog._ok_btn.isEnabled())
        callbacks.pop()(True)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog._ok_btn.isEnabled())
        self.assertFalse(dialog._apply_btn.isEnabled())
        dialog.close()
        self.assertFalse(dialog.isVisible())

    def test_a_save_that_does_not_start_leaves_the_dialog_usable(self):
        def fail(_settings, _completed):
            raise OSError

        for save_async, error in ((lambda *_args: False, None), (fail, OSError)):
            with self.subTest(error=error):
                dialog = self._dialog(save_async)
                if error is None:
                    dialog._on_ok()
                    dialog._on_apply()
                else:
                    with self.assertRaises(error):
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
                dialog._on_apply()
                callbacks.pop()(True)
                self.assertTrue(dialog.isVisible())
                dialog.reject()
                self.assertFalse(dialog.isVisible())

    def test_the_first_scale_can_be_saved_again_after_another_one(self):
        saved = []

        def save(settings, completed):
            saved.append(settings.scale_factor2)
            completed(True)
            return True

        dialog = self._dialog(save)
        dialog._apply_btn.click()
        dialog._custom_factor2_edit.setText("48")
        self.assertTrue(dialog._apply_btn.isEnabled())
        dialog._ok_btn.click()
        self.assertEqual(saved, [96.0, 48.0])
        self.assertFalse(dialog.isVisible())

    def test_apply_after_a_refused_ok_keeps_the_dialog_open(self):
        callbacks = []
        dialog = self._dialog(
            lambda _settings, completed: callbacks.append(completed) or True
        )
        dialog._custom_factor2_edit.setText("")
        with patch(_WARNING):
            dialog._ok_btn.click()
        dialog._custom_factor2_edit.setText("96")
        dialog._apply_btn.click()
        callbacks.pop()(True)
        self.assertTrue(dialog.isVisible())

    def test_apply_after_a_failed_ok_keeps_the_dialog_open(self):
        callbacks = []
        dialog = self._dialog(
            lambda _settings, completed: callbacks.append(completed) or True
        )
        dialog._ok_btn.click()
        with patch(_WARNING):
            callbacks.pop()(False)
        dialog._apply_btn.click()
        callbacks.pop()(True)
        self.assertTrue(dialog.isVisible())

    def test_ok_answered_at_once_closes_only_when_it_was_saved(self):
        for saved in (True, False):
            with self.subTest(saved=saved), patch(_WARNING):
                dialog = self._dialog(
                    lambda _settings, completed, saved=saved: completed(saved) or True
                )
                dialog._ok_btn.click()
                self.assertEqual(dialog.isVisible(), not saved)


class SetScaleDialogOstLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _ost_dialog(self, save_async):
        dialog = SetScaleDialog(None, None, 1.0, 48.0, Mock(), save_async_fn=save_async)
        self.addCleanup(delete, dialog)
        dialog._custom_radio.setChecked(True)
        dialog._custom_factor2_edit.setText("96")
        return dialog

    def _run_with_ost(self, dialog, steps):
        bus = EventBus()

        def ost(active):
            bus.publish(AppEvents.OST_STATUS_CHANGED, active=active)

        with patch.object(dialog, "exec", side_effect=lambda: steps(ost)):
            exec_with_ost_blocking(dialog, bus)

    def _assert_locked(self, dialog, locked):
        self.assertEqual(
            [
                widget.isEnabled()
                for widget in (dialog._ok_btn, dialog._custom_factor2_edit)
            ],
            [not locked] * 2,
        )

    def test_a_save_that_ends_while_on_screen_takeoff_runs_keeps_the_lock(self):
        for success in (True, False):
            with (
                self.subTest(success=success),
                patch(
                    "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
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


class SetScaleDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = SetScaleDialog(None, None, 1.0, 96.0, Mock())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Set Scale", ["Scale style:", ":"]
        )
