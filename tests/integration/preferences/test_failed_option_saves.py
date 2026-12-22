import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.config_service import ConfigService
from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ost_visualizer.presentation.dialogs.options.dialog import OptionsDialog
from tests.presentation.components.font_support import (
    register_test_fonts as _font_support_register_test_fonts,
)


class FailedOptionSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _font_support_register_test_fonts()

    def setUp(self):
        # Exceptions raised inside Qt slots are reported through sys.excepthook and
        # would otherwise be swallowed; fail the test if any occur.
        errors = []
        hook = patch("sys.excepthook", side_effect=lambda *error: errors.append(error))
        hook.start()
        self.addCleanup(hook.stop)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "config.json"
        self.repository = JsonConfigRepository(self.path)
        self.model = ConfigAggregate(self.repository)
        self.bus = EventBus()
        self.service = ConfigService(self.model, self.bus)

    def dialog(self):
        dialog = OptionsDialog(
            self.model.snapshot(),
            apply_callback=self.service.update_app_options,
            reset_callback=lambda: (
                self.service.update_app_options(Config()),
                self.model.snapshot(),
            )[1],
        )
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)
        return dialog

    def test_failed_apply_preserves_saved_state_and_retry_persists_and_publishes(self):
        original = self.model.snapshot()
        saved = self.path.read_bytes()
        events = []
        self.bus.subscribe(
            AppEvents.APP_CONFIG_UPDATED, lambda **event: events.append(event)
        )
        dialog = self.dialog()
        dialog._toolbar_text_check.setChecked(False)
        with (
            patch.object(
                self.repository, "save", side_effect=OSError("disk unavailable")
            ),
            patch(
                "ost_visualizer.presentation.dialogs.options.dialog.show_warning"
            ) as warning,
        ):
            dialog._apply_button.click()
        warning.assert_called_once()
        self.assertTrue(dialog._apply_button.isEnabled())
        self.assertEqual(events, [])
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(self.model.snapshot(), original)
        dialog._apply_button.click()
        self.assertFalse(dialog._apply_button.isEnabled())
        self.assertEqual(len(events), 1)
        self.assertFalse(
            ConfigAggregate(JsonConfigRepository(self.path))
            .snapshot()
            .show_toolbar_text
        )
        dialog.accept()
        self.assertEqual(len(events), 1)

    def test_failed_reset_all_preserves_saved_settings_until_retry(self):
        self.service.update_app_options({"show_toolbar_text": False})
        original = self.model.snapshot()
        saved = self.path.read_bytes()
        dialog = self.dialog()
        with patch(
            "ost_visualizer.presentation.dialogs.options.dialog.confirm",
            return_value=True,
        ):
            with (
                patch.object(
                    self.repository, "save", side_effect=OSError("disk unavailable")
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.options.dialog.show_warning"
                ) as warning,
            ):
                dialog._reset_all_button.click()
            warning.assert_called_once()
            self.assertEqual(self.model.snapshot(), original)
            self.assertEqual(self.path.read_bytes(), saved)
            self.assertFalse(dialog._toolbar_text_check.isChecked())
            dialog._reset_all_button.click()
        self.assertTrue(
            ConfigAggregate(JsonConfigRepository(self.path))
            .snapshot()
            .show_toolbar_text
        )
