import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from ost_visualizer.application.dtos.license_view_model_dto import LicenseViewModelDto
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.dialogs.license_dialog import LicenseDialog
from ost_visualizer.presentation.texts import (
    LICENSE_DIALOG_BUTTON_ACTIVATE,
    LICENSE_DIALOG_LABEL_ACTIVATE,
    LICENSE_DIALOG_LABEL_DEACTIVATE,
    LICENSE_DIALOG_LABEL_EXPIRES,
    LICENSE_DIALOG_LABEL_EXPIRES_N_A,
    LICENSE_DIALOG_LABEL_PROCESSING,
    LICENSE_DIALOG_MESSAGE_ARE_YOU_SURE_YOU_WANT_TO,
    LICENSE_DIALOG_MESSAGE_FAILED_TO_ACTIVATE_LICENSE,
    LICENSE_DIALOG_MESSAGE_FAILED_TO_DEACTIVATE_LICENSE,
    LICENSE_DIALOG_MESSAGE_LICENSE_HAS_BEEN_DEACTIVATED,
    LICENSE_DIALOG_MESSAGE_PLEASE_ENTER_A_LICENSE_KEY,
    LICENSE_DIALOG_MESSAGE_YOUR_LICENSE_HAS_BEEN_SUCCESSFULLY_ACTIVATED,
    LICENSE_DIALOG_TITLE_ACTIVATION_FAILED,
    LICENSE_DIALOG_TITLE_DEACTIVATE_LICENSE,
    LICENSE_DIALOG_TITLE_DEACTIVATION_FAILED,
    LICENSE_DIALOG_TITLE_LICENSE_ACTIVATED,
    LICENSE_DIALOG_TITLE_LICENSE_DEACTIVATED,
    LICENSE_DIALOG_TITLE_MISSING_LICENSE_KEY,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.utils.dialog_lifecycle_support import (
    FakeEventBus,
    FakeEventBus as _dialog_lifecycle_support_FakeEventBus,
    FakeIconProvider as _dialog_lifecycle_support_FakeIconProvider,
    FakeLicenseOrchestrator,
    FakeLicenseOrchestrator as _dialog_lifecycle_support_FakeLicenseOrchestrator,
    _app as _dialog_lifecycle_support__app,
)


def _view_model_unavailable() -> RuntimeError:
    return RuntimeError("view model unavailable")


class _CountingLicenseOrchestrator(_dialog_lifecycle_support_FakeLicenseOrchestrator):
    def __init__(self, view_model=None):
        super().__init__(view_model)
        self.view_model_reads = 0

    def get_view_model(self):
        self.view_model_reads += 1
        return super().get_view_model()


class DialogLifecycleTests(unittest.TestCase):
    def _delete_dialog_on_cleanup(self, dialog):
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)

    def test_license_dialog_ignores_stale_status_event_after_cleanup(self):
        _dialog_lifecycle_support__app()
        event_bus = _dialog_lifecycle_support_FakeEventBus()
        orchestrator = _CountingLicenseOrchestrator()
        dialog = LicenseDialog(
            _dialog_lifecycle_support_FakeIconProvider(),
            None,
            orchestrator,
            event_bus,
        )
        self._delete_dialog_on_cleanup(dialog)
        self.assertEqual(
            event_bus.subscriptions,
            [(AppEvents.LICENSE_STATUS_CHANGED, dialog._on_license_status_changed)],
        )
        self.assertEqual(orchestrator.view_model_reads, 1)
        dialog._on_license_status_changed()
        self.assertEqual(orchestrator.view_model_reads, 2)
        dialog.done(0)
        dialog._on_license_status_changed()
        self.assertEqual(orchestrator.view_model_reads, 2)
        self.assertEqual(
            event_bus.unsubscriptions,
            [(AppEvents.LICENSE_STATUS_CHANGED, dialog._on_license_status_changed)],
        )
        self.assertIsNone(dialog.event_bus)
        self.assertIsNone(dialog.license_orchestrator)

    def test_license_dialog_projects_hardware_identity_failure(self):
        _dialog_lifecycle_support__app()
        event_bus = _dialog_lifecycle_support_FakeEventBus()
        message = "The machine identity is unavailable."
        dialog = LicenseDialog(
            _dialog_lifecycle_support_FakeIconProvider(),
            None,
            _dialog_lifecycle_support_FakeLicenseOrchestrator(
                LicenseViewModelDto(
                    has_license=False,
                    message=message,
                    hardware_identity_available=False,
                )
            ),
            event_bus,
        )
        self._delete_dialog_on_cleanup(dialog)
        try:
            self.assertEqual(
                dialog.status_label.text(), "Status: Hardware ID Unavailable"
            )
            self.assertEqual(dialog.status_label.toolTip(), message)
            self.assertEqual(
                dialog.expiry_label.text(), LICENSE_DIALOG_LABEL_EXPIRES_N_A
            )
            self.assertEqual(
                dialog.action_button.text(), LICENSE_DIALOG_BUTTON_ACTIVATE
            )
            self.assertTrue(dialog.license_key_input.isEnabled())
        finally:
            dialog.done(0)

    def test_license_dialog_projects_activated_and_not_activated_states(self):
        _dialog_lifecycle_support__app()
        activated = _dialog_lifecycle_support_FakeLicenseOrchestrator(
            LicenseViewModelDto(
                has_license=True,
                expiry_date="2030-12-31T00:00:00",
                license_key="KEY-123",
                message="Active",
            )
        )
        dialog = LicenseDialog(
            _dialog_lifecycle_support_FakeIconProvider(),
            None,
            activated,
            _dialog_lifecycle_support_FakeEventBus(),
        )
        self._delete_dialog_on_cleanup(dialog)
        try:
            self.assertEqual(dialog.status_label.text(), "Status: Activated")
            self.assertEqual(dialog.status_label.toolTip(), "Active")
            self.assertEqual(dialog.expiry_label.text(), "Expires: 12/31/2030")
            self.assertEqual(dialog.license_key_input.text(), "KEY-123")
            self.assertFalse(dialog.license_key_input.isEnabled())
            self.assertEqual(dialog.action_button.text(), "Deactivate")
            activated._view_model = LicenseViewModelDto(has_license=False)
            dialog._update_display()
            self.assertEqual(dialog.status_label.text(), "Status: Not Activated")
            self.assertEqual(
                dialog.expiry_label.text(), LICENSE_DIALOG_LABEL_EXPIRES_N_A
            )
            self.assertEqual(dialog.license_key_input.text(), "")
            self.assertTrue(dialog.license_key_input.isEnabled())
            self.assertEqual(
                dialog.action_button.text(), LICENSE_DIALOG_BUTTON_ACTIVATE
            )
        finally:
            dialog.done(0)

    def test_license_dialog_constructor_failure_unsubscribes_event_callback(self):
        _dialog_lifecycle_support__app()
        event_bus = EventBus()
        recording_bus = _dialog_lifecycle_support_FakeEventBus()

        class FailingLicenseOrchestrator(
            _dialog_lifecycle_support_FakeLicenseOrchestrator
        ):
            def get_view_model(self):
                raise _view_model_unavailable()

        with self.assertRaisesRegex(RuntimeError, "view model unavailable"):
            LicenseDialog(
                _dialog_lifecycle_support_FakeIconProvider(),
                None,
                FailingLicenseOrchestrator(),
                event_bus,
            )
        with self.assertRaisesRegex(RuntimeError, "view model unavailable"):
            LicenseDialog(
                _dialog_lifecycle_support_FakeIconProvider(),
                None,
                FailingLicenseOrchestrator(),
                recording_bus,
            )
        self.assertEqual(len(recording_bus.subscriptions), 1)
        self.assertEqual(recording_bus.unsubscriptions, recording_bus.subscriptions)
        event_bus.publish(AppEvents.LICENSE_STATUS_CHANGED, has_license=False)


class _RequestRecordingOrchestrator(_dialog_lifecycle_support_FakeLicenseOrchestrator):
    def __init__(self, licensed):
        super().__init__()
        self.requests = []
        self.set_licensed(licensed)

    def set_licensed(self, licensed):
        self._view_model = LicenseViewModelDto(
            has_license=licensed, license_key="KEY-123" if licensed else ""
        )

    def has_valid_license(self):
        return self._view_model.has_license

    def activate_license_async(self, license_key, on_complete):
        self.requests.append(("activate", license_key, on_complete))

    def deactivate_license_async(self, on_complete):
        self.requests.append(("deactivate", None, on_complete))


class LicenseDialogActionTests(unittest.TestCase):
    MODULE = "ost_visualizer.presentation.dialogs.license_dialog"

    def setUp(self):
        _dialog_lifecycle_support__app()
        self.messages = {}
        for name in ("show_warning", "show_info", "confirm"):
            patcher = patch(f"{self.MODULE}.{name}")
            self.messages[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def _dialog(self, *, licensed, callback=None):
        orchestrator = _RequestRecordingOrchestrator(licensed)
        dialog = LicenseDialog(
            _dialog_lifecycle_support_FakeIconProvider(),
            None,
            orchestrator,
            _dialog_lifecycle_support_FakeEventBus(),
            callback,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog, orchestrator

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _controls(self, dialog):
        return (
            dialog.action_button.isEnabled(),
            dialog.close_button.isEnabled(),
            dialog.license_key_input.isEnabled(),
        )

    def test_activating_without_a_key_asks_for_one_and_requests_nothing(self):
        dialog, orchestrator = self._dialog(licensed=False)
        dialog.license_key_input.setText("   ")
        self._click(dialog.action_button)
        self.messages["show_warning"].assert_called_once_with(
            dialog,
            LICENSE_DIALOG_TITLE_MISSING_LICENSE_KEY,
            LICENSE_DIALOG_MESSAGE_PLEASE_ENTER_A_LICENSE_KEY,
            validation=True,
        )
        self.assertEqual(orchestrator.requests, [])
        self.assertEqual(self._controls(dialog), (True, True, True))

    def test_an_activation_locks_the_dialog_until_it_answers_and_reports_success(self):
        status_changes = []
        dialog, orchestrator = self._dialog(
            licensed=False, callback=lambda: status_changes.append(True)
        )
        dialog.license_key_input.setText("  KEY-123 ")
        self._click(dialog.action_button)
        self.assertEqual(
            [request[:2] for request in orchestrator.requests],
            [("activate", "KEY-123")],
        )
        self.assertEqual(self._controls(dialog), (False, False, False))
        self.assertEqual(dialog.action_button.text(), LICENSE_DIALOG_LABEL_PROCESSING)
        self.assertEqual(status_changes, [])
        orchestrator.set_licensed(True)
        orchestrator.requests[0][2](True, "")
        self.assertEqual(status_changes, [True])
        self.messages["show_info"].assert_called_once_with(
            dialog,
            LICENSE_DIALOG_TITLE_LICENSE_ACTIVATED,
            LICENSE_DIALOG_MESSAGE_YOUR_LICENSE_HAS_BEEN_SUCCESSFULLY_ACTIVATED,
        )
        self.messages["show_warning"].assert_not_called()
        self.assertEqual(self._controls(dialog), (True, True, False))
        self.assertEqual(dialog.license_key_input.text(), "KEY-123")
        self.assertEqual(dialog.action_button.text(), LICENSE_DIALOG_LABEL_DEACTIVATE)

    def test_a_failed_activation_tells_the_reason_and_can_be_repeated(self):
        for reason, shown in (
            ("The key is in use.", "The key is in use."),
            ("", LICENSE_DIALOG_MESSAGE_FAILED_TO_ACTIVATE_LICENSE),
        ):
            with self.subTest(reason=reason):
                self.messages["show_warning"].reset_mock()
                dialog, orchestrator = self._dialog(licensed=False)
                dialog.license_key_input.setText("KEY-123")
                self._click(dialog.action_button)
                orchestrator.requests[0][2](False, reason)
                self.messages["show_warning"].assert_called_once_with(
                    dialog, LICENSE_DIALOG_TITLE_ACTIVATION_FAILED, shown
                )
                self.messages["show_info"].assert_not_called()
                self.assertEqual(self._controls(dialog), (True, True, True))
                self.assertEqual(
                    dialog.action_button.text(), LICENSE_DIALOG_LABEL_ACTIVATE
                )

    def test_a_deactivation_is_requested_only_after_yes(self):
        dialog, orchestrator = self._dialog(licensed=True)
        self.messages["confirm"].return_value = False
        self._click(dialog.action_button)
        self.messages["confirm"].assert_called_once_with(
            dialog,
            LICENSE_DIALOG_TITLE_DEACTIVATE_LICENSE,
            LICENSE_DIALOG_MESSAGE_ARE_YOU_SURE_YOU_WANT_TO,
        )
        self.assertEqual(orchestrator.requests, [])
        self.assertEqual(self._controls(dialog), (True, True, False))

    def test_a_confirmed_deactivation_reports_success(self):
        status_changes = []
        dialog, orchestrator = self._dialog(
            licensed=True, callback=lambda: status_changes.append(True)
        )
        self._click(dialog.action_button)
        self.assertEqual(
            [request[0] for request in orchestrator.requests], ["deactivate"]
        )
        self.assertEqual(self._controls(dialog), (False, False, False))
        self.assertEqual(dialog.action_button.text(), LICENSE_DIALOG_LABEL_PROCESSING)
        orchestrator.set_licensed(False)
        orchestrator.requests[0][2](True, "")
        self.assertEqual(status_changes, [True])
        self.messages["show_info"].assert_called_once_with(
            dialog,
            LICENSE_DIALOG_TITLE_LICENSE_DEACTIVATED,
            LICENSE_DIALOG_MESSAGE_LICENSE_HAS_BEEN_DEACTIVATED,
        )
        self.messages["show_warning"].assert_not_called()
        self.assertEqual(self._controls(dialog), (True, True, True))
        self.assertEqual(dialog.license_key_input.text(), "")
        self.assertEqual(dialog.action_button.text(), LICENSE_DIALOG_LABEL_ACTIVATE)

    def test_a_failed_deactivation_tells_the_reason_and_keeps_the_license(self):
        for reason, shown in (
            ("No connection.", "No connection."),
            ("", LICENSE_DIALOG_MESSAGE_FAILED_TO_DEACTIVATE_LICENSE),
        ):
            with self.subTest(reason=reason):
                self.messages["show_warning"].reset_mock()
                dialog, orchestrator = self._dialog(licensed=True)
                self._click(dialog.action_button)
                orchestrator.requests[0][2](False, reason)
                self.messages["show_warning"].assert_called_once_with(
                    dialog, LICENSE_DIALOG_TITLE_DEACTIVATION_FAILED, shown
                )
                self.messages["show_info"].assert_not_called()
                self.assertEqual(self._controls(dialog), (True, True, False))
                self.assertEqual(
                    dialog.action_button.text(), LICENSE_DIALOG_LABEL_DEACTIVATE
                )

    def test_an_answer_after_the_dialog_closed_is_ignored(self):
        for licensed in (False, True):
            with self.subTest(licensed=licensed):
                status_changes = []
                dialog, orchestrator = self._dialog(
                    licensed=licensed,
                    callback=lambda changes=status_changes: changes.append(True),
                )
                dialog.license_key_input.setText("KEY-123")
                self._click(dialog.action_button)
                dialog.close()
                self.assertIsNone(dialog.event_bus)
                orchestrator.requests[0][2](True, "")
                self.assertEqual(status_changes, [])
                self.messages["show_info"].assert_not_called()

    def test_a_destroyed_dialog_ignores_answers_and_status_events(self):
        for licensed in (False, True):
            with self.subTest(licensed=licensed):
                orchestrator = _RequestRecordingOrchestrator(licensed)
                dialog = LicenseDialog(
                    _dialog_lifecycle_support_FakeIconProvider(),
                    None,
                    orchestrator,
                    _dialog_lifecycle_support_FakeEventBus(),
                )
                dialog.show()
                dialog.license_key_input.setText("KEY-123")
                self._click(dialog.action_button)
                delete(dialog)
                orchestrator.requests[0][2](True, "")
                dialog._on_license_status_changed()
                self.messages["show_info"].assert_not_called()

    def test_the_close_button_closes_the_dialog(self):
        dialog, _orchestrator = self._dialog(licensed=False)
        self._click(dialog.close_button)
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(dialog.event_bus)

    def test_an_expiry_that_is_no_date_is_shown_as_it_came(self):
        dialog, orchestrator = self._dialog(licensed=True)
        orchestrator._view_model = LicenseViewModelDto(
            has_license=True, expiry_date="2030-13-31T00:00:00"
        )
        dialog._on_license_status_changed()
        self.assertEqual(
            dialog.expiry_label.text(),
            LICENSE_DIALOG_LABEL_EXPIRES.format(formatted="2030-13-31"),
        )

    def test_the_status_has_a_tooltip_only_when_there_is_a_message(self):
        dialog, orchestrator = self._dialog(licensed=False)
        self.assertEqual(dialog.status_label.toolTip(), "")
        orchestrator._view_model = LicenseViewModelDto(
            has_license=False, license_key="", message="No license was found."
        )
        dialog._update_display()
        self.assertEqual(dialog.status_label.toolTip(), "No license was found.")

    def test_a_stored_key_without_a_valid_license_is_shown_and_can_be_changed(self):
        dialog = LicenseDialog(
            _dialog_lifecycle_support_FakeIconProvider(),
            None,
            _dialog_lifecycle_support_FakeLicenseOrchestrator(
                LicenseViewModelDto(has_license=False, license_key="OLD-KEY")
            ),
            _dialog_lifecycle_support_FakeEventBus(),
        )
        self.addCleanup(delete, dialog)
        self.assertEqual(dialog.license_key_input.text(), "OLD-KEY")
        self.assertTrue(dialog.license_key_input.isEnabled())

    def test_the_typed_key_stays_after_a_failed_activation(self):
        for stored in ("", "OLD-KEY"):
            with self.subTest(stored=stored):
                dialog, orchestrator = self._dialog(licensed=False)
                orchestrator._view_model = LicenseViewModelDto(
                    has_license=False, license_key=stored
                )
                dialog.license_key_input.setText("KEY-12E")
                self._click(dialog.action_button)
                dialog._on_license_status_changed()
                orchestrator.requests[0][2](False, "The key is unknown.")
                self.assertEqual(dialog.license_key_input.text(), "KEY-12E")
                dialog.license_key_input.setText("KEY-123")
                dialog._on_license_status_changed()
                self.assertEqual(dialog.license_key_input.text(), "KEY-123")

    def test_a_key_kept_after_a_failure_goes_away_with_a_later_license(self):
        for answer in (True, None):
            with self.subTest(answer=answer):
                dialog, orchestrator = self._dialog(licensed=False)
                dialog.license_key_input.setText("KEY-12E")
                self._click(dialog.action_button)
                orchestrator.requests[0][2](False, "")
                dialog.license_key_input.setText("KEY-123")
                self._click(dialog.action_button)
                orchestrator.set_licensed(True)
                if answer:
                    orchestrator.requests[1][2](True, "")
                else:
                    dialog._on_license_status_changed()
                self.assertEqual(dialog.license_key_input.text(), "KEY-123")
                orchestrator.set_licensed(False)
                dialog._on_license_status_changed()
                self.assertEqual(dialog.license_key_input.text(), "")


class LicenseDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = LicenseDialog(Mock(), None, FakeLicenseOrchestrator(), FakeEventBus())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self,
            dialog,
            "License Authorization",
            [
                "License overview",
                "Status: Not Activated",
                "Expires: N/A",
                "License key:",
            ],
        )
