"""A config.json from a version that could hide single toolbar items."""

import json
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets
from shiboken6 import delete, isValid

import tests.integration.docking.test_layout_persistence as persistence
from ost_visualizer.application.services.config_service import ConfigService
from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ost_visualizer.presentation.dialogs.options.dialog import OptionsDialog
from ost_visualizer.presentation.utils.dock_items import TAKEOFF_STRIP_TOOLBARS

OLD_KEY = "hidden_takeoff_toolbar_items"
OLD_HIDDEN = ["line_annotation_tool", "page_selector", "page_settings", "zoom_in"]
ITEMS = {
    "Navigation": ["Previous Page", "", "Next Page"],
    "Tools": ["Select", "Place", "Pan", "Zoom"],
    "Annotation": [
        "Dimension",
        "Text",
        "Highlight",
        "Arrow",
        "Line",
        "Rectangle",
        "Oval",
        "Polygon",
        "Cloud",
        "Ink",
        "Hotlink",
        "Named View",
    ],
    "Zoom": ["Reset View", "Zoom In", "Zoom Out", "Zoom"],
    "Settings": ["Settings"],
}


class OldConfigFileTests(persistence.DockLayoutPersistenceTests):
    def setUp(self):
        super().setUp()
        self.path = self.folder / "config.json"
        self.folder.mkdir(parents=True)

    def write_old(self, value):
        old = {**Config(show_toolbar_text=False).to_dict(), OLD_KEY: value}
        self.path.write_text(json.dumps(old), encoding="utf-8")
        return self.path.read_bytes()

    def stored(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def load(self):
        return ConfigAggregate(JsonConfigRepository(self.path))

    def test_the_old_key_is_ignored_and_the_next_save_drops_it(self):
        for value in (OLD_HIDDEN, [], None, "text", [1]):
            with self.subTest(value=value):
                before = self.write_old(value)
                with self.assertNoLogs(level="INFO"):
                    model = self.load()
                self.assertEqual(model.snapshot(), Config(show_toolbar_text=False))
                self.assertEqual(self.path.read_bytes(), before)
                ConfigService(model, EventBus()).update_app_options(
                    {"show_edges": True}
                )
                wanted = Config(show_toolbar_text=False, show_edges=True)
                self.assertEqual(self.stored(), wanted.to_dict())
                self.assertNotIn(OLD_KEY, self.stored())
                self.assertEqual(self.load().snapshot(), wanted)

    def test_reset_all_settings_works_after_an_old_file(self):
        self.write_old(OLD_HIDDEN)
        model = self.load()
        service = ConfigService(model, EventBus())

        def reset():
            service.update_app_options(Config())
            return model.snapshot()

        dialog = OptionsDialog(
            model.snapshot(),
            apply_callback=service.update_app_options,
            reset_callback=reset,
        )
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)
        self.assertFalse(dialog._toolbar_text_check.isChecked())
        with patch(
            "ost_visualizer.presentation.dialogs.options.dialog.confirm",
            return_value=True,
        ):
            dialog._reset_all_button.click()
        self.assertTrue(dialog._toolbar_text_check.isChecked())
        self.assertFalse(dialog._apply_button.isEnabled())
        self.assertEqual(self.stored(), Config().to_dict())
        self.assertNotIn(OLD_KEY, self.stored())

    def test_the_window_shows_every_item_the_old_file_had_hidden(self):
        self.write_old(OLD_HIDDEN)
        with self.assertNoLogs(level="WARNING"), self.main_window() as window:
            window.resize(1800, 900)
            host = self.open_takeoff(window)
            shown = {}
            for spec in TAKEOFF_STRIP_TOOLBARS:
                toolbar = host.findChild(
                    QtWidgets.QWidget, f"dockGrip:{spec.key}"
                ).parentWidget()
                bar = toolbar.findChild(QtWidgets.QToolBar)
                self.assertTrue(host.is_item_shown(spec.key))
                self.assertTrue(all(item.isVisible() for item in bar.actions()))
                self.assertTrue(
                    all(bar.widgetForAction(i).isVisible() for i in bar.actions())
                )
                shown[spec.label] = [item.text() for item in bar.actions()]
            self.assertEqual(shown, ITEMS)
            self.close(window)


def load_tests(loader, _tests, _pattern):
    names = [n for n in vars(OldConfigFileTests) if n.startswith("test_")]
    return unittest.TestSuite(OldConfigFileTests(name) for name in names)
