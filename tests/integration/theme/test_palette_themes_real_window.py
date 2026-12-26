"""The palette themes on a real main window (offscreen, generated settings only)."""

import importlib
import json
import os
import tempfile
import unittest
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt
from shiboken6 import delete, isValid

from ost_visualizer.config.di_config import (
    read_startup_theme_choice,
)
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.presentation.dialogs.about_dialog import AboutDialog
from ost_visualizer.presentation.dialogs.keyboard_shortcuts_dialog import (
    KeyboardShortcutsDialog,
)
from ost_visualizer.presentation.dialogs.options.dialog import OptionsDialog
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.utils import theme, themed_icon
from ost_visualizer.presentation.utils.palette_themes import (
    DARK_PALETTE_THEMES,
    LIGHT_PALETTE_THEMES,
    build_palette,
)
from ost_visualizer.presentation.utils.qt_window_icon_provider import (
    QtWindowIconProvider,
)
from tests.helpers.app_composition import compose_isolated_application
from tests.helpers.qt_leaks import flush_deferred_deletes, guard_top_level_widgets

_enter_startup_patches = importlib.import_module(
    "tests.integration.lifecycle.test_main_window_startup"
)._enter_startup_patches
Role = QtGui.QPalette.ColorRole
OPAQUE = 255
ICON_PROBE_SIZE = 64


class _StyleHints:
    def __init__(self):
        self.calls = []

    def setColorScheme(self, scheme):
        self.calls.append(("set", scheme))

    def unsetColorScheme(self):
        self.calls.append(("unset",))


class _RealWindow:
    """A configured MainWindow on a generated home folder, no database loaded."""

    def __init__(self, saved_theme=None):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self._temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home = Path(self._temporary.name)
        if saved_theme is not None:
            settings = self.home / ".ost_visualizer"
            settings.mkdir()
            (settings / "config.json").write_text(
                json.dumps({"theme": saved_theme}), encoding="utf-8"
            )
        self._stack = ExitStack()
        _enter_startup_patches(self._stack, self.home)
        self.hints = _StyleHints()
        self._stack.enter_context(
            patch.object(theme, "_style_hints", return_value=self.hints)
        )
        theme.apply_theme_choice(read_startup_theme_choice())
        self._stack.enter_context(
            patch(
                "ost_visualizer.presentation.dialogs.options.fonts_colors_tab."
                "resolve_font_definition",
                side_effect=lambda definition: definition,
            )
        )
        container = compose_isolated_application(self._stack, self.home)
        self.controller = container.get("app_controller")
        self.window = MainWindow(self.controller)
        self.window.resize(1200, 800)
        self.window.show()
        self.app.processEvents()

    def close(self):
        theme.apply_theme_choice(Config.THEME_SYSTEM)
        window = self.window
        if isValid(window):
            window._workspace_state_coordinator.cleanup()
            window.event_coordinator.cleanup()
            window.handlers.ui_event.cleanup()
            window.license_coordinator.cleanup()
            window.ui_access_manager.cleanup()
            window._mcp_context_bridge.cleanup()
            window._ai_takeoff_bridge.cleanup()
            window.hide()
            window.deleteLater()
        self.controller.cleanup()
        flush_deferred_deletes()
        self._stack.close()
        self._temporary.cleanup()

    def theme_actions(self):
        return list(self.window.menu_controller._variable_actions["theme"])

    def choose(self, theme_id):
        (action,) = [a for a in self.theme_actions() if a.data() == theme_id]
        action.trigger()
        self.app.processEvents()

    def saved_theme(self):
        config = self.home / ".ost_visualizer" / "config.json"
        return json.loads(config.read_text(encoding="utf-8"))["theme"]


def _icon_colors(icon):
    image = icon.pixmap(ICON_PROBE_SIZE, ICON_PROBE_SIZE).toImage()
    return Counter(
        image.pixelColor(x, y).name()
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() == OPAQUE
    )


class PaletteThemeRealWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real = _RealWindow()
        cls.app = cls.real.app
        cls.window = cls.real.window

    @classmethod
    def tearDownClass(cls):
        cls.real.close()

    def setUp(self):
        guard_top_level_widgets(self)
        self.addCleanup(self.real.choose, Config.THEME_SYSTEM)

    def _themed_action_icon(self):
        own_actions = set(self.window.findChildren(QtGui.QAction))
        for binding in themed_icon._REGISTRY.values():
            target = binding.target_ref()
            if (
                binding.hex_color is None
                and target in own_actions
                and not target.icon().isNull()
            ):
                return target
        self.fail("no themed action icon")
        return None

    def test_each_theme_from_the_view_menu_repaints_the_window_icons_and_views(self):
        viewer = self.window.opengl_viewer
        backgrounds = []
        with patch.object(
            viewer, "set_background_color", side_effect=backgrounds.append
        ):
            for palette_theme in DARK_PALETTE_THEMES + LIGHT_PALETTE_THEMES:
                with self.subTest(theme=palette_theme.theme_id):
                    self.real.hints.calls.clear()
                    self.real.choose(palette_theme.theme_id)
                    expected = build_palette(palette_theme.theme_id)
                    window_color = expected.color(Role.Window)
                    self.assertEqual(self.app.palette(), expected)
                    self.assertEqual(
                        self.window.palette().color(Role.Window), window_color
                    )
                    self.assertEqual(
                        self.real.hints.calls,
                        [
                            (
                                "set",
                                Qt.ColorScheme.Dark
                                if palette_theme.dark
                                else Qt.ColorScheme.Light,
                            )
                        ],
                    )
                    self.assertEqual(self.real.saved_theme(), palette_theme.theme_id)
                    self.assertEqual(
                        theme.current_theme_choice(), palette_theme.theme_id
                    )
                    self.assertEqual(
                        [a.data() for a in self.real.theme_actions() if a.isChecked()],
                        [palette_theme.theme_id],
                    )
                    text_color = expected.color(Role.WindowText).name()
                    self.assertEqual(themed_icon.current_text_hex(), text_color)
                    self.assertIn(
                        text_color, _icon_colors(self._themed_action_icon().icon())
                    )
                    self.assertEqual(
                        self.window.plan_view.backgroundBrush().color(), window_color
                    )
                    self.assertEqual(backgrounds[-1], window_color)

    def test_open_dialogs_follow_a_theme_switch(self):
        dialogs = [
            AboutDialog(QtWindowIconProvider(), self.window),
            KeyboardShortcutsDialog(self.window, {}),
            OptionsDialog(Config(), self.window),
        ]
        for dialog in dialogs:
            self.addCleanup(delete, dialog)
            dialog.show()
        self.app.processEvents()
        for theme_id in ("nord", "github_light", "dracula"):
            self.real.choose(theme_id)
            expected = build_palette(theme_id)
            for dialog in dialogs:
                with self.subTest(theme=theme_id, dialog=type(dialog).__name__):
                    self.assertEqual(
                        dialog.palette().color(Role.Window),
                        expected.color(Role.Window),
                    )
                    self.assertEqual(
                        dialog.palette().color(Role.Text), expected.color(Role.Text)
                    )
        for dialog in dialogs:
            dialog.close()

    def test_switching_back_and_forth_ends_on_the_palette_qt_gave_first(self):
        first = QtGui.QPalette(self.app.palette())
        for theme_id in (
            "nord",
            "github_light",
            Config.THEME_DARK,
            "one_dark_two",
            Config.THEME_LIGHT,
            "catppuccin_latte",
            Config.THEME_SYSTEM,
        ):
            self.real.choose(theme_id)
            self.assertEqual(self.real.saved_theme(), theme_id)
        self.assertEqual(self.app.palette(), first)
        self.assertFalse(self.app.testAttribute(Qt.ApplicationAttribute.AA_SetPalette))
        self.assertEqual(
            themed_icon.current_text_hex(), first.color(Role.WindowText).name()
        )
        self.assertEqual(
            self.window.plan_view.backgroundBrush().color(), first.color(Role.Window)
        )


class SavedPaletteThemeStartupTests(unittest.TestCase):
    def test_a_saved_palette_theme_is_checked_and_applied_after_startup(self):
        guard_top_level_widgets(self)
        real = _RealWindow(saved_theme="monokai")
        self.addCleanup(real.close)
        self.assertEqual(real.app.palette(), build_palette("monokai"))
        self.assertEqual(
            [a.data() for a in real.theme_actions() if a.isChecked()], ["monokai"]
        )

    def test_an_unknown_saved_theme_starts_on_system_with_one_warning(self):
        guard_top_level_widgets(self)
        with self.assertLogs(level="WARNING") as logs:
            real = _RealWindow(saved_theme="solarized")
            self.addCleanup(real.close)
        warnings = [
            record.getMessage()
            for record in logs.records
            if "theme" in record.getMessage()
        ]
        self.assertEqual(warnings, ["Invalid theme in config; using default 'system'"])
        self.assertEqual(theme.current_theme_choice(), Config.THEME_SYSTEM)
        self.assertEqual(
            [a.data() for a in real.theme_actions() if a.isChecked()],
            [Config.THEME_SYSTEM],
        )
        self.assertEqual(real.saved_theme(), Config.THEME_SYSTEM)


if __name__ == "__main__":
    unittest.main()
