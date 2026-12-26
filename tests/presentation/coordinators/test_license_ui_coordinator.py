import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.license_view_model_dto import LicenseViewModelDto
from ost_visualizer.presentation.coordinators import (
    license_ui_coordinator as license_ui_coordinator_module,
)
from ost_visualizer.presentation.coordinators.license_ui_coordinator import (
    LicenseUICoordinator,
)
from tests.presentation.utils.dialog_lifecycle_support import (
    FakeEventBus as _dialog_lifecycle_support_FakeEventBus,
    FakeLicenseOrchestrator as _dialog_lifecycle_support_FakeLicenseOrchestrator,
    _app as _dialog_lifecycle_support__app,
)


def _dialog_failed() -> RuntimeError:
    return RuntimeError("dialog failed")


class DialogLifecycleTests(unittest.TestCase):
    def test_license_dialog_return_does_not_touch_cleaned_coordinator(self):
        status_updates = []
        menu_updates = []
        coordinator = LicenseUICoordinator(
            window=object(),
            icon_provider=object(),
            license_orchestrator=_dialog_lifecycle_support_FakeLicenseOrchestrator(),
            event_bus=_dialog_lifecycle_support_FakeEventBus(),
            status_panel=type(
                "StatusPanel",
                (),
                {
                    "set_license_active": lambda _self, active: status_updates.append(
                        active
                    )
                },
            )(),
            menu_controller=type(
                "MenuController",
                (),
                {"update_menu_states": lambda _self: menu_updates.append(True)},
            )(),
        )

        class ClosingLicenseDialog:
            def __init__(self, *_args):
                self.license_orchestrator = object()
                self.event_bus = object()

            def exec(self):
                coordinator.cleanup()

            def cleanup(self):
                self.license_orchestrator = None
                self.event_bus = None

            def deleteLater(self):
                pass

        with patch.object(
            license_ui_coordinator_module,
            "LicenseDialog",
            ClosingLicenseDialog,
        ):
            coordinator.show_dialog()
        self.assertEqual(status_updates, [])
        self.assertEqual(menu_updates, [])

    def test_license_dialog_return_tolerates_parent_destroying_dialog(self):
        _dialog_lifecycle_support__app()
        status_updates = []
        menu_updates = []

        def set_license_active(active):
            return status_updates.append(active)

        coordinator = LicenseUICoordinator(
            window=object(),
            icon_provider=object(),
            license_orchestrator=_dialog_lifecycle_support_FakeLicenseOrchestrator(),
            event_bus=_dialog_lifecycle_support_FakeEventBus(),
            status_panel=SimpleNamespace(set_license_active=set_license_active),
            menu_controller=SimpleNamespace(
                update_menu_states=lambda: menu_updates.append(True)
            ),
        )

        class DestroyedLicenseDialog(QtWidgets.QDialog):
            def __init__(self, *_args):
                super().__init__()
                self.license_orchestrator = object()
                self.event_bus = object()

            def exec(self):
                delete(self)
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                self.license_orchestrator = None
                self.event_bus = None

        with patch.object(
            license_ui_coordinator_module,
            "LicenseDialog",
            DestroyedLicenseDialog,
        ):
            coordinator.show_dialog()
        # The coordinator is still open, so the post-dialog refresh still runs.
        self.assertEqual(status_updates, [False])
        self.assertEqual(menu_updates, [True])

    def test_license_dialog_return_refreshes_status_and_menus_while_open(self):
        status_updates = []
        menu_updates = []
        dialogs = []
        icon_provider = object()
        window = object()
        orchestrator = _dialog_lifecycle_support_FakeLicenseOrchestrator(
            LicenseViewModelDto(has_license=True)
        )
        event_bus = _dialog_lifecycle_support_FakeEventBus()

        def set_license_active(active):
            return status_updates.append(active)

        coordinator = LicenseUICoordinator(
            window=window,
            icon_provider=icon_provider,
            license_orchestrator=orchestrator,
            event_bus=event_bus,
            status_panel=SimpleNamespace(set_license_active=set_license_active),
            menu_controller=SimpleNamespace(
                update_menu_states=lambda: menu_updates.append(True)
            ),
        )

        class RecordingLicenseDialog:
            def __init__(self, *args):
                self.args = args
                self.executed = False
                self.cleaned = False
                dialogs.append(self)

            def exec(self):
                self.executed = True

            def cleanup(self):
                self.cleaned = True

            def deleteLater(self):
                pass

        with patch.object(
            license_ui_coordinator_module,
            "LicenseDialog",
            RecordingLicenseDialog,
        ):
            coordinator.show_dialog()
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(
            dialogs[0].args,
            (
                icon_provider,
                window,
                orchestrator,
                event_bus,
                coordinator.update_license_ui,
            ),
        )
        self.assertTrue(dialogs[0].executed)
        self.assertTrue(dialogs[0].cleaned)
        self.assertEqual(status_updates, [True])
        self.assertEqual(menu_updates, [True])

    def test_license_dialog_cleanup_and_refresh_run_when_dialog_raises(self):
        status_updates = []
        dialogs = []

        def set_license_active(active):
            return status_updates.append(active)

        coordinator = LicenseUICoordinator(
            window=object(),
            icon_provider=object(),
            license_orchestrator=_dialog_lifecycle_support_FakeLicenseOrchestrator(),
            event_bus=_dialog_lifecycle_support_FakeEventBus(),
            status_panel=SimpleNamespace(set_license_active=set_license_active),
            menu_controller=SimpleNamespace(update_menu_states=lambda: None),
        )

        class RaisingLicenseDialog:
            def __init__(self, *_args):
                self.cleaned = False
                dialogs.append(self)

            def exec(self):
                raise _dialog_failed()

            def cleanup(self):
                self.cleaned = True

            def deleteLater(self):
                pass

        with (
            patch.object(
                license_ui_coordinator_module,
                "LicenseDialog",
                RaisingLicenseDialog,
            ),
            self.assertRaisesRegex(RuntimeError, "dialog failed"),
        ):
            coordinator.show_dialog()
        self.assertTrue(dialogs[0].cleaned)
        self.assertEqual(status_updates, [False])

    def open_coordinator(self, orchestrator, shown):
        return LicenseUICoordinator(
            window=object(),
            icon_provider=object(),
            license_orchestrator=orchestrator,
            event_bus=_dialog_lifecycle_support_FakeEventBus(),
            status_panel=SimpleNamespace(
                set_license_active=lambda active: shown.append(("panel", active))
            ),
            menu_controller=SimpleNamespace(
                update_menu_states=lambda: shown.append("menus")
            ),
        )

    def test_the_start_of_the_license_check_shows_the_first_status(self):
        shown = []

        def start():
            shown.append("license check started")
            orchestrator.get_view_model = lambda: LicenseViewModelDto(has_license=True)

        orchestrator = _dialog_lifecycle_support_FakeLicenseOrchestrator()
        orchestrator.initialize = start
        coordinator = self.open_coordinator(orchestrator, shown)
        self.assertEqual(shown, [])
        coordinator.initialize()
        self.assertEqual(shown, ["license check started", ("panel", True), "menus"])
        shown.clear()
        coordinator.cleanup()
        coordinator.initialize()
        self.assertEqual(shown, [])

    def test_a_changed_status_is_read_again_for_the_panel_and_the_menus(self):
        for active in (True, False):
            with self.subTest(active=active):
                shown = []
                coordinator = self.open_coordinator(
                    _dialog_lifecycle_support_FakeLicenseOrchestrator(
                        LicenseViewModelDto(has_license=active)
                    ),
                    shown,
                )
                coordinator.on_license_status_changed(not active)
                self.assertEqual(shown, [("panel", active), "menus"])

    def test_closed_coordinator_does_not_open_dialog_or_update(self):
        status_updates = []

        def set_license_active(active):
            return status_updates.append(active)

        coordinator = LicenseUICoordinator(
            window=object(),
            icon_provider=object(),
            license_orchestrator=_dialog_lifecycle_support_FakeLicenseOrchestrator(),
            event_bus=_dialog_lifecycle_support_FakeEventBus(),
            status_panel=SimpleNamespace(set_license_active=set_license_active),
            menu_controller=SimpleNamespace(update_menu_states=lambda: None),
        )
        coordinator.cleanup()
        with patch.object(
            license_ui_coordinator_module,
            "LicenseDialog",
            side_effect=AssertionError("closed coordinator must not open a dialog"),
        ):
            coordinator.show_dialog()
        coordinator.on_license_status_changed(True)
        coordinator.update_license_ui()
        self.assertEqual(status_updates, [])
