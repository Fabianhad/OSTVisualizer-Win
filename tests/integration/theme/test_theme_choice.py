import importlib
import os
import subprocess
import sys
import textwrap
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt
from shiboken6 import delete

from ost_visualizer.config.di_config import read_startup_theme_choice
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.folder import Folder
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ost_visualizer.presentation.components.conditions_sidebar import ConditionsSidebar
from ost_visualizer.presentation.components.menu_builder import MenuBuilder
from ost_visualizer.presentation.components.page_combo import (
    PageComboBox,
    SinglePageComboBox,
)
from ost_visualizer.presentation.controllers.menu_controller import MenuController
from ost_visualizer.presentation.managers.app_config_presentation_manager import (
    AppConfigPresentationManager,
)
from ost_visualizer.presentation.utils import theme
from ost_visualizer.presentation.utils.palette_themes import build_palette
from ost_visualizer.presentation.visualization.renderers.threejs import threejs_renderer
from ost_visualizer.presentation.windows.view_window import ViewWindow
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT

DARK_PALETTE_THEME_IDS = (
    "atom_one",
    "blender",
    "catppuccin_frappe",
    "catppuccin_macchiato",
    "catppuccin_mocha",
    "dracula",
    "github_dark",
    "modern_dark",
    "monokai",
    "nord",
    "one_dark_two",
)
LIGHT_PALETTE_THEME_IDS = ("catppuccin_latte", "github_light", "modern_light")
DARK_THEME_NAMES = [
    "Atom One",
    "Blender",
    "Catppuccin Frappe",
    "Catppuccin Macchiato",
    "Catppuccin Mocha",
    "Dracula",
    "GitHub Dark",
    "Modern Dark",
    "Monokai",
    "Nord",
    "One Dark Two",
]
LIGHT_THEME_NAMES = ["Catppuccin Latte", "GitHub Light", "Modern Light"]


class _PaletteChangeCounter(QtCore.QObject):
    def __init__(self, app):
        super().__init__()
        self.count = 0
        app.installEventFilter(self)

    def eventFilter(self, _watched, event):
        if event.type() == QtCore.QEvent.Type.ApplicationPaletteChange:
            self.count += 1
        return False


class _StyleHints:
    def __init__(self):
        self.calls = []

    def setColorScheme(self, scheme):
        self.calls.append(("set", scheme))

    def unsetColorScheme(self):
        self.calls.append(("unset",))


class _Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.hints = _StyleHints()
        patcher = patch.object(theme, "_style_hints", return_value=self.hints)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(theme.apply_theme_choice, Config.THEME_SYSTEM)


class ThemeSourceTests(_Fixture):
    def test_each_choice_drives_the_qt_colour_scheme_and_is_remembered(self):
        for choice, call in (
            ("dark", ("set", Qt.ColorScheme.Dark)),
            ("light", ("set", Qt.ColorScheme.Light)),
            ("system", ("unset",)),
        ):
            with self.subTest(choice=choice):
                self.hints.calls.clear()
                theme.apply_theme_choice(choice)
                self.assertEqual(self.hints.calls, [call])
                self.assertEqual(theme.current_theme_choice(), choice)

    def test_an_unknown_choice_follows_the_system(self):
        theme.apply_theme_choice("dark")
        self.hints.calls.clear()
        theme.apply_theme_choice("neon")
        self.assertEqual(self.hints.calls, [("unset",)])
        self.assertEqual(theme.current_theme_choice(), "system")

    def test_a_palette_theme_sets_its_palette_and_its_dark_or_light_scheme(self):
        for choice in (*DARK_PALETTE_THEME_IDS, *LIGHT_PALETTE_THEME_IDS):
            with self.subTest(choice=choice):
                self.hints.calls.clear()
                theme.apply_theme_choice(choice)
                expected = (
                    Qt.ColorScheme.Dark
                    if choice in DARK_PALETTE_THEME_IDS
                    else Qt.ColorScheme.Light
                )
                self.assertEqual(self.hints.calls, [("set", expected)])
                self.assertEqual(theme.current_theme_choice(), choice)
                self.assertEqual(self.app.palette(), build_palette(choice))
                self.assertTrue(
                    self.app.testAttribute(Qt.ApplicationAttribute.AA_SetPalette)
                )

    def test_system_dark_and_light_give_back_the_qt_palette_they_had_before(self):
        untouched = QtGui.QPalette(self.app.palette())
        for choice in ("system", "dark", "light"):
            with self.subTest(choice=choice):
                theme.apply_theme_choice("nord")
                self.hints.calls.clear()
                theme.apply_theme_choice(choice)
                self.assertEqual(len(self.hints.calls), 1)
                self.assertEqual(self.app.palette(), untouched)
                self.assertFalse(
                    self.app.testAttribute(Qt.ApplicationAttribute.AA_SetPalette)
                )

    def test_system_dark_and_light_never_set_a_palette_of_their_own(self):
        with patch.object(QtWidgets.QApplication, "setPalette") as set_palette:
            for choice in ("system", "dark", "light", "dark", "system"):
                theme.apply_theme_choice(choice)
        set_palette.assert_not_called()

    def test_applying_the_current_palette_theme_again_does_not_repalette(self):
        theme.apply_theme_choice("dracula")
        self.app.processEvents()
        changes = _PaletteChangeCounter(self.app)
        self.addCleanup(self.app.removeEventFilter, changes)
        theme.apply_theme_choice("dracula")
        self.app.processEvents()
        self.assertEqual(changes.count, 0)
        theme.apply_theme_choice("nord")
        self.app.processEvents()
        self.assertGreater(changes.count, 0)

    def test_the_scheme_choice_names_the_dark_or_light_side_of_each_theme(self):
        for choice, expected in (
            ("system", "system"),
            ("dark", "dark"),
            ("light", "light"),
            ("neon", "system"),
            *((choice, "dark") for choice in DARK_PALETTE_THEME_IDS),
            *((choice, "light") for choice in LIGHT_PALETTE_THEME_IDS),
        ):
            with self.subTest(choice=choice):
                theme.apply_theme_choice(choice)
                self.assertEqual(theme.current_theme_scheme(), expected)


class ThemeMenuTests(_Fixture):
    def _menu(self, saved):
        chosen = []
        shared_keys = []
        pending = list(MenuBuilder(None, {})._get_menu_definition().values())
        while pending:
            for item in pending.pop():
                if item[0] == "shared":
                    shared_keys.append(item[1])
                elif item[0] == "cascade":
                    pending.append(item[2])
        result = MenuBuilder(
            None,
            {"set_theme": chosen.append},
            state_getters={"theme": lambda: saved},
            shared_actions={key: QtGui.QAction(key) for key in shared_keys},
        ).create_menu()
        self.addCleanup(result.menu_bar.deleteLater)
        return result, chosen

    def _theme_actions(self, result):
        theme_menu = result.menus["theme"]
        dark_menu = result.menus["dark themes"]
        light_menu = result.menus["light themes"]
        return theme_menu.actions()[:3] + dark_menu.actions() + light_menu.actions()

    def test_view_theme_lists_system_dark_light_then_dark_and_light_themes(self):
        result, _chosen = self._menu("system")
        view = result.menus["view"]
        theme_menu = result.menus["theme"]
        self.assertIn(theme_menu.menuAction(), view.actions())
        self.assertEqual(theme_menu.title(), "Theme")
        top = theme_menu.actions()
        self.assertEqual(
            ["<sep>" if action.isSeparator() else action.text() for action in top],
            ["System", "Dark", "Light", "<sep>", "Dark Themes", "Light Themes"],
        )
        self.assertIs(top[4].menu(), result.menus["dark themes"])
        self.assertIs(top[5].menu(), result.menus["light themes"])
        self.assertEqual(
            [action.text() for action in result.menus["dark themes"].actions()],
            DARK_THEME_NAMES,
        )
        self.assertEqual(
            [action.data() for action in result.menus["dark themes"].actions()],
            list(DARK_PALETTE_THEME_IDS),
        )
        self.assertEqual(
            [action.text() for action in result.menus["light themes"].actions()],
            LIGHT_THEME_NAMES,
        )
        self.assertEqual(
            [action.data() for action in result.menus["light themes"].actions()],
            list(LIGHT_PALETTE_THEME_IDS),
        )

    def test_every_theme_entry_is_one_exclusive_choice_with_the_saved_one_checked(
        self,
    ):
        every_id = (
            "system",
            "dark",
            "light",
            *DARK_PALETTE_THEME_IDS,
            *LIGHT_PALETTE_THEME_IDS,
        )
        for saved in every_id:
            with self.subTest(saved=saved):
                result, chosen = self._menu(saved)
                actions = self._theme_actions(result)
                self.assertEqual([action.data() for action in actions], list(every_id))
                self.assertTrue(all(action.isCheckable() for action in actions))
                group = actions[0].actionGroup()
                self.assertTrue(group.isExclusive())
                self.assertEqual({action.actionGroup() for action in actions}, {group})
                self.assertEqual(
                    [action.data() for action in actions if action.isChecked()],
                    [saved],
                )
                target = actions[2] if saved != "light" else actions[-1]
                target.trigger()
                self.assertEqual(chosen, [target.data()])
                self.assertEqual(
                    [action for action in actions if action.isChecked()], [target]
                )

    def test_the_controller_saves_the_choice_and_reports_the_saved_one(self):
        config_service = Mock()
        config_service.get_config_snapshot.return_value = replace(
            Config(), theme="dark"
        )
        controller = MenuController.__new__(MenuController)
        controller.config_service = config_service
        controller.window = Mock()
        controller.handlers = Mock()
        controller.project_data = Mock()
        controller._export_formats = []
        controller.ui_state_manager = SimpleNamespace(state=SimpleNamespace())
        self.assertEqual(controller._get_state_getters()["theme"](), "dark")
        controller._set_theme("light")
        self.assertEqual(
            controller._get_menu_callbacks()["set_theme"], controller._set_theme
        )
        config_service.update_app_options.assert_called_once_with(
            {"theme": "light"}, keep_unsaved=True
        )


class ThemeApplyTests(_Fixture):
    def _window(self):
        return SimpleNamespace(
            _refresh_annotation_style_controls=lambda: None,
            takeoff_sidebar=None,
            plan_view=None,
            get_annotation_window=lambda: None,
            get_view_window=lambda: None,
            toolbar_manager=None,
            native_3d_views=list,
        )

    def test_applying_the_options_applies_the_saved_theme(self):
        for choice, call in (
            ("dark", ("set", Qt.ColorScheme.Dark)),
            ("light", ("set", Qt.ColorScheme.Light)),
            ("system", ("unset",)),
            ("monokai", ("set", Qt.ColorScheme.Dark)),
            ("modern_light", ("set", Qt.ColorScheme.Light)),
        ):
            with self.subTest(choice=choice):
                self.hints.calls.clear()
                config_model = Mock()
                config_model.theme = choice
                config_model.snapshot.return_value = replace(Config(), theme=choice)
                manager = AppConfigPresentationManager()
                with (
                    patch.object(manager, "apply_toolbar_text"),
                    patch.object(manager, "apply_native_3d_config"),
                    patch(
                        "ost_visualizer.presentation.managers."
                        "app_config_presentation_manager."
                        "apply_config_owned_annotation_defaults"
                    ),
                ):
                    manager.apply(self._window(), config_model)
                self.assertEqual(self.hints.calls, [call])


class StartupThemeTests(unittest.TestCase):
    class _Repository:
        def __init__(self, outcome):
            self.outcome = outcome

        def load(self):
            if isinstance(self.outcome, BaseException):
                raise self.outcome
            return self.outcome

    def test_the_saved_choice_is_read_before_the_first_window(self):

        for outcome, expected in (
            (replace(Config(), theme="dark"), "dark"),
            (replace(Config(), theme="light"), "light"),
            (replace(Config(), theme="nord"), "nord"),
            (replace(Config(), theme="github_light"), "github_light"),
            (Config(), "system"),
            (replace(Config(), theme="purple"), "system"),
            (FileNotFoundError("config.json"), "system"),
            (ValueError("Invalid JSON"), "system"),
            (TypeError("theme must be text"), "system"),
            (OSError("locked"), "system"),
        ):
            with (
                self.subTest(outcome=outcome),
                self.assertNoLogs(level="WARNING"),
            ):
                self.assertEqual(
                    read_startup_theme_choice(self._Repository(outcome)), expected
                )

    def test_a_number_that_is_not_finite_does_not_change_the_startup_theme(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            for number in ("Infinity", "NaN"):
                path.write_text(
                    f'{{"theme": "dark", "crosshair_line_thickness": {number}}}',
                    encoding="utf-8",
                )
                repository = JsonConfigRepository(path)
                with (
                    self.subTest(number=number),
                    self.assertLogs(repository.logger, "WARNING"),
                ):
                    self.assertEqual(read_startup_theme_choice(repository), "dark")

    def test_without_a_repository_the_settings_folder_of_the_user_is_read(self):
        with (
            TemporaryDirectory() as home,
            patch.dict(os.environ, {"USERPROFILE": home}),
        ):
            self.assertEqual(Path.home(), Path(home))
            self.assertEqual(read_startup_theme_choice(), "system")
            folder = Path(home) / ".ost_visualizer"
            folder.mkdir()
            (folder / "config.json").write_text('{"theme": "nord"}', encoding="utf-8")
            self.assertEqual(read_startup_theme_choice(), "nord")

    def test_main_applies_the_saved_theme_before_the_splash_screen(self):
        source = (REPO_ROOT / "ost_visualizer" / "main.py").read_text(encoding="utf-8")
        body = source[source.index("def main():") :]
        self.assertLess(
            body.index("apply_theme_choice(read_startup_theme_choice())"),
            body.index("SplashScreen()"),
        )


def _dark_palette():
    palette = QtGui.QPalette(QtWidgets.QApplication.instance().palette())
    palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor("#202124"))
    palette.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor("#eeeeee"))
    palette.setColor(
        QtGui.QPalette.ColorGroup.Disabled,
        QtGui.QPalette.ColorRole.Text,
        QtGui.QColor("#445566"),
    )
    return palette


class LiveThemeSwitchTests(unittest.TestCase):
    """Offscreen Qt ignores setColorScheme, so the switch is delivered the way Qt
    delivers it on Windows: a new application palette."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.original = QtGui.QPalette(self.app.palette())
        self.addCleanup(self.app.setPalette, self.original)

    def _switch(self):
        self.app.setPalette(_dark_palette())
        self.app.processEvents()

    def test_an_open_dialog_and_a_detached_window_follow_a_switch(self):
        _DetachedPageViewManagerLifecycleFixture = importlib.import_module(
            "tests.presentation.windows.components.test_window"
        )._DetachedPageViewManagerLifecycleFixture

        dialog = QtWidgets.QDialog()
        self.addCleanup(delete, dialog)
        maker = _DetachedPageViewManagerLifecycleFixture()
        detached = maker._make_toolbar_window(ViewWindow)
        self.addCleanup(lambda: (detached.cleanup(), detached.deleteLater()))
        self._switch()
        for widget in (dialog, detached):
            with self.subTest(widget=type(widget).__name__):
                self.assertEqual(
                    widget.palette().color(QtGui.QPalette.ColorRole.Window).name(),
                    "#202124",
                )

    def test_the_plan_view_background_follows_a_switch(self):
        IntelligentPasteGuideTests = importlib.import_module(
            "tests.integration.placement.test_intelligent_paste_guides"
        ).IntelligentPasteGuideTests

        view = IntelligentPasteGuideTests._view(self)
        self._switch()
        self.assertEqual(view.backgroundBrush().color().name(), "#202124")

    def test_a_non_placeable_condition_follows_a_switch_and_new_sidebars_too(self):
        conditions = {
            "c1": Condition(uid="c1", name="Hidden", layer_visible=False),
            "c2": Condition(uid="c2", name="Shown", layer_visible=True),
        }
        before = ConditionsSidebar(None)
        self.addCleanup(delete, before)
        before.load_conditions(conditions, {}, "Project")
        self._switch()
        after = ConditionsSidebar(None)
        self.addCleanup(delete, after)
        after.load_conditions(conditions, {}, "Project")
        for sidebar in (before, after):
            with self.subTest(sidebar="before" if sidebar is before else "after"):
                hidden = sidebar._condition_items["c1"]
                shown = sidebar._condition_items["c2"]
                self.assertEqual(hidden.foreground(0).color().name(), "#445566")
                self.assertEqual(shown.foreground(0).style(), Qt.BrushStyle.NoBrush)

    def test_page_folders_follow_a_switch_and_new_combos_too(self):
        bid = Bid(
            "bid-1",
            "Bid",
            folders={"f1": Folder("f1", "Plans", pages=[Page("p1", "First")])},
        )
        combos = []
        for combo_cls in (PageComboBox, SinglePageComboBox):
            combo = combo_cls()
            self.addCleanup(delete, combo)
            combo.load_bid(bid, set())
            combos.append(combo)
        self._switch()
        for combo_cls in (PageComboBox, SinglePageComboBox):
            combo = combo_cls()
            self.addCleanup(delete, combo)
            combo.load_bid(bid, set())
            combos.append(combo)
        for combo in combos:
            with self.subTest(combo=type(combo).__name__):
                folder = combo._model.invisibleRootItem().child(0)
                self.assertEqual(folder.text(), "Plans")
                self.assertEqual(folder.foreground().color().name(), "#eeeeee")


class HtmlExportThemeTests(_Fixture):
    def _start_script(self):

        page = threejs_renderer._generate_html({"view_options": {}}, "Title")
        start = page.index("var appTheme = ")
        return page[start : page.index(";", start)]

    def test_the_export_starts_in_the_chosen_theme_and_system_leaves_the_browser(
        self,
    ):
        for choice, expected in (
            ("dark", 'var appTheme = "dark"'),
            ("light", 'var appTheme = "light"'),
            ("system", 'var appTheme = ""'),
            ("nord", 'var appTheme = "dark"'),
            ("one_dark_two", 'var appTheme = "dark"'),
            ("github_light", 'var appTheme = "light"'),
            ("catppuccin_latte", 'var appTheme = "light"'),
        ):
            with self.subTest(choice=choice):
                theme.apply_theme_choice(choice)
                self.assertEqual(self._start_script(), expected)


class DiscardedWidgetTests(unittest.TestCase):
    """A discarded widget in a reference cycle is destroyed by the garbage
    collector, which must not run while Qt's widget list is being converted: the
    list would then hold a destroyed widget, and touching it crashes. The script
    runs in a child process because the failure is an access violation."""

    SCRIPT = textwrap.dedent(
        """
        import gc
        from PySide6 import QtWidgets
        from ost_visualizer.presentation.utils.theme import apply_theme_choice
        app = QtWidgets.QApplication([])
        for attempt in range(300):
            gc.collect()
            gc.disable()
            for _ in range(12):
                discarded = QtWidgets.QWidget()
                discarded.cycle = discarded
            del discarded
            tabs = [QtWidgets.QTabWidget() for _ in range(12)]
            gc.set_threshold(1 + attempt % 60)
            gc.enable()
            apply_theme_choice("system")
            assert gc.isenabled()
        print("done")
        """
    )

    def test_a_theme_switch_survives_discarded_widgets(self):
        result = subprocess.run(
            [sys.executable, "-B", "-c", self.SCRIPT],
            cwd=str(REPO_ROOT),
            env=isolated_child_environment(self, QT_QPA_PLATFORM="offscreen"),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            (result.returncode, result.stdout.split()), (0, ["done"]), result.stderr
        )


@skips.requires_windows
class NativeColorSchemeTests(unittest.TestCase):
    """Runs Qt's native Windows platform in a child process (no window is shown)
    and sends the WM_SETTINGCHANGE notification Windows sends on a theme change."""

    SCRIPT = textwrap.dedent(
        """
        import ctypes, sys
        from PySide6 import QtWidgets
        from PySide6.QtCore import Qt
        from ost_visualizer.presentation.utils.theme import (
            apply_theme_choice, configure_application_style
        )
        app = QtWidgets.QApplication([])
        configure_application_style(app)
        widget = QtWidgets.QWidget()
        hwnd = int(widget.winId())
        def os_change():
            ctypes.windll.user32.SendMessageW(
                hwnd, 0x001A, 0, ctypes.c_wchar_p("ImmersiveColorSet")
            )
            app.processEvents()
            return app.styleHints().colorScheme().name
        apply_theme_choice("system")
        system = app.styleHints().colorScheme().name
        print("system", system, os_change())
        for choice in ("dark", "light"):
            apply_theme_choice(choice)
            print(choice, app.styleHints().colorScheme().name, os_change())
        """
    )

    def test_dark_and_light_ignore_an_os_change_and_system_follows_it(self):
        env = isolated_child_environment(self, QT_QPA_PLATFORM="windows")
        result = subprocess.run(
            [sys.executable, "-B", "-c", self.SCRIPT],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {
            line.split()[0]: line.split()[1:] for line in result.stdout.splitlines()
        }
        self.assertEqual(rows["dark"], ["Dark", "Dark"])
        self.assertEqual(rows["light"], ["Light", "Light"])
        self.assertIn(rows["system"][0], ("Dark", "Light"))
        self.assertEqual(rows["system"][1], rows["system"][0])


if __name__ == "__main__":
    unittest.main()
