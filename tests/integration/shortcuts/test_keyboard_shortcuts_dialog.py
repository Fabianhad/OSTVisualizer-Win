import importlib
import logging
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.application.app_controller import AppController
from ost_visualizer.application.services.working_directory_service import (
    WorkingDirectoryService,
)
from ost_visualizer.infrastructure.logging.logger_factory import LoggerFactory
from ost_visualizer.presentation.actions.action_ids import ACTION_KEYBOARD_SHORTCUTS
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.dialogs.about_dialog import AboutDialog
from ost_visualizer.presentation.dialogs.keyboard_shortcuts_dialog import (
    KeyboardShortcutsDialog,
)
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.managers import shortcut_registry as registry
from ost_visualizer.presentation.managers.shortcut_manager import ShortcutManager
from ost_visualizer.presentation.texts import (
    KEYBOARD_SHORTCUTS_DIALOG_HEADER_ACTION,
    KEYBOARD_SHORTCUTS_DIALOG_HEADER_CONTEXT,
    KEYBOARD_SHORTCUTS_DIALOG_HEADER_KEYS,
    KEYBOARD_SHORTCUTS_DIALOG_TITLE_KEYBOARD_SHORTCUTS,
    MENU_BUILDER_ACTION_ABOUT_OST_VISUALIZER,
    MENU_BUILDER_ACTION_KEYBOARD_SHORTCUTS,
)
from ost_visualizer.presentation.windows.mesh_view_window import MeshViewWindow
from tests.helpers.app_composition import compose_isolated_application
from tests.helpers.qt_leaks import flush_deferred_deletes
from tests.presentation.windows.detached_controls_support import FakeWindowIconProvider

_NATIVE = QtGui.QKeySequence.SequenceFormat.NativeText


def _tests_must_not_discover_or_load() -> RuntimeError:
    return RuntimeError("tests must not discover or load databases")


def _rows(dialog, visible_only=True):
    rows = []
    tree = dialog.tree
    for index in range(tree.topLevelItemCount()):
        category = tree.topLevelItem(index)
        if visible_only and category.isHidden():
            continue
        for child_index in range(category.childCount()):
            child = category.child(child_index)
            if visible_only and child.isHidden():
                continue
            rows.append((category.text(0), child.text(0), child.text(1), child.text(2)))
    return rows


def _visible_categories(dialog):
    tree = dialog.tree
    return [
        tree.topLevelItem(i).text(0)
        for i in range(tree.topLevelItemCount())
        if not tree.topLevelItem(i).isHidden()
    ]


class KeyboardShortcutsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _dialog(self, actions=None):
        dialog = KeyboardShortcutsDialog(None, actions)
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)
        return dialog

    def test_the_dialog_lists_every_entry_under_its_category(self):
        dialog = self._dialog()
        self.assertEqual(
            dialog.windowTitle(), KEYBOARD_SHORTCUTS_DIALOG_TITLE_KEYBOARD_SHORTCUTS
        )
        header = dialog.tree.headerItem()
        self.assertEqual(
            [header.text(i) for i in range(dialog.tree.columnCount())],
            [
                KEYBOARD_SHORTCUTS_DIALOG_HEADER_ACTION,
                KEYBOARD_SHORTCUTS_DIALOG_HEADER_KEYS,
                KEYBOARD_SHORTCUTS_DIALOG_HEADER_CONTEXT,
            ],
        )
        self.assertEqual(_visible_categories(dialog), list(registry.CATEGORY_ORDER))
        expected = [
            (
                entry.category,
                entry.action,
                registry.display_keys(entry),
                entry.context,
            )
            for category in registry.CATEGORY_ORDER
            for entry in registry.SHORTCUT_ENTRIES
            if entry.category == category
        ]
        self.assertEqual(_rows(dialog), expected)

    def test_the_filter_matches_action_keys_and_category_and_clears(self):
        dialog = self._dialog()
        everything = _rows(dialog)
        rotate_keys = registry.display_keys(registry.entry("tools.rotate"))
        dialog.filter_edit.setText(rotate_keys)
        self.assertIn(rotate_keys, [row[2] for row in _rows(dialog)])
        self.assertTrue(
            all(rotate_keys.lower() in row[2].lower() for row in _rows(dialog))
        )
        dialog.filter_edit.setText("layers")
        self.assertEqual(
            [row[1] for row in _rows(dialog)],
            [registry.entry("view.layers_sidebar").action],
        )
        category = registry.entry("3d.delete").category
        dialog.filter_edit.setText(category.upper())
        self.assertTrue(_rows(dialog))
        self.assertTrue(
            all(category.lower() in " ".join(row).lower() for row in _rows(dialog))
        )
        dialog.filter_edit.setText("no shortcut matches this")
        self.assertEqual(_rows(dialog), [])
        self.assertEqual(_visible_categories(dialog), [])
        dialog.filter_edit.clear()
        self.assertEqual(_rows(dialog), everything)

    def test_keys_come_from_the_live_action(self):
        action = QtGui.QAction("Undo")
        action.setShortcut(QtGui.QKeySequence("Ctrl+Alt+U"))
        dialog = self._dialog({"undo": action})
        undo_rows = [
            row for row in _rows(dialog) if row[1] == registry.entry("edit.undo").action
        ]
        self.assertEqual(
            [row[2] for row in undo_rows],
            [QtGui.QKeySequence("Ctrl+Alt+U").toString(_NATIVE)],
        )

    def test_mouse_gestures_are_listed_in_their_own_categories_with_conditions(self):
        dialog = self._dialog()
        for category in registry.GESTURE_CATEGORIES:
            with self.subTest(category=category):
                self.assertIn(category, _visible_categories(dialog))
        ctrl_zoom = registry.entry("plan_mouse.ctrl_click_zoom")
        self.assertIn(ctrl_zoom.category, registry.GESTURE_CATEGORIES)
        self.assertIn(
            (
                ctrl_zoom.category,
                ctrl_zoom.action,
                registry.display_keys(ctrl_zoom),
                ctrl_zoom.context,
            ),
            _rows(dialog),
        )
        self.assertIn("advanced mouse controls", ctrl_zoom.context)

    def test_a_theme_switch_keeps_the_filter_and_the_selected_row(self):
        dialog = self._dialog()
        dialog.filter_edit.setText("page")
        category = dialog.tree.topLevelItem(
            list(registry.CATEGORY_ORDER).index(
                registry.entry("navigation.next_page").category
            )
        )
        selected = category.child(0)
        dialog.tree.setCurrentItem(selected)
        rows = _rows(dialog)
        original = QtGui.QPalette(self.app.palette())
        self.addCleanup(self.app.setPalette, original)
        dark = QtGui.QPalette(original)
        dark.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor("#202124"))
        dark.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor("#202124"))
        dark.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor("#eeeeee"))
        for palette in (dark, original):
            self.app.setPalette(palette)
            self.app.processEvents()
            self.assertEqual(dialog.filter_edit.text(), "page")
            self.assertIs(dialog.tree.currentItem(), selected)
            self.assertEqual(_rows(dialog), rows)
            self.assertEqual(
                dialog.tree.palette().color(QtGui.QPalette.ColorRole.Base).name(),
                palette.color(QtGui.QPalette.ColorRole.Base).name(),
            )
        self.assertEqual(dialog.styleSheet(), "")
        for row_item in [category, selected]:
            self.assertEqual(
                row_item.foreground(0).style(), QtCore.Qt.BrushStyle.NoBrush
            )

    def test_escape_closes_and_the_dialog_is_keyboard_accessible(self):
        dialog = self._dialog()
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.isModal())
        self.assertIs(dialog.focusWidget(), dialog.filter_edit)
        self.assertGreaterEqual(dialog.width(), 600)
        self.assertGreaterEqual(dialog.height(), 400)
        self.assertNotEqual(dialog.minimumSize(), dialog.maximumSize())
        QtTest.QTest.keyClick(dialog.filter_edit, QtCore.Qt.Key.Key_Tab)
        self.assertIs(dialog.focusWidget(), dialog.tree)
        QtTest.QTest.keyClick(dialog.tree, QtCore.Qt.Key.Key_Escape)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)


def _refuse(*_args, **_kwargs):
    raise _tests_must_not_discover_or_load()


class RealWindowShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

        cls._temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        home = Path(cls._temporary.name)
        cls._stack = ExitStack()
        stack = cls._stack
        stack.enter_context(patch.object(Path, "home", return_value=home))
        stack.enter_context(patch.object(LoggerFactory, "configure"))
        stack.enter_context(
            patch.object(
                LoggerFactory,
                "get_logger",
                return_value=logging.getLogger("test.keyboard_shortcuts"),
            )
        )
        stack.enter_context(patch.object(QtCore.QTimer, "singleShot"))
        stack.enter_context(
            patch.object(AppController, "load_files_from_config", _refuse)
        )
        stack.enter_context(
            patch.object(WorkingDirectoryService, "discover_databases", _refuse)
        )
        stack.enter_context(
            patch(
                "ost_visualizer.presentation.utils.annotation_defaults."
                "resolve_font_definition",
                side_effect=lambda definition: definition,
            )
        )
        container = compose_isolated_application(stack, home)
        cls.controller = container.get("app_controller")
        cls.window = MainWindow(cls.controller)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.controller.cleanup()
        finally:
            # The window is never shown and QTimer.singleShot is patched, so it
            # cannot take the real close path; delete it so no top-level window
            # outlives the class.
            if isValid(cls.window):
                delete(cls.window)
            flush_deferred_deletes()
            cls._stack.close()
            cls._temporary.cleanup()

    def _live_window_sequences(self):
        found = set()
        for action in self.window.findChildren(QtGui.QAction):
            for sequence in action.shortcuts():
                if not sequence.isEmpty():
                    found.add(sequence.toString())
        for shortcut in self.window.findChildren(QtGui.QShortcut):
            found.add(shortcut.key().toString())
        return found

    def test_every_live_shortcut_of_the_main_window_is_in_the_registry(self):
        declared = {
            ShortcutManager.sequence(entry.action_key).toString()
            for entry in registry.SHORTCUT_ENTRIES
            if entry.action_key is not None
        } | {
            # Key entries with a modifier are window shortcuts too (Ctrl+F in
            # the Projects list).
            QtGui.QKeySequence(
                QtCore.QKeyCombination(entry.modifiers, entry.key)
            ).toString()
            for entry in registry.SHORTCUT_ENTRIES
            if entry.key is not None
            and entry.modifiers != QtCore.Qt.KeyboardModifier.NoModifier
        }
        live = self._live_window_sequences()
        self.assertTrue(live)
        self.assertEqual(live - declared, set())

    def test_every_registry_action_shortcut_has_a_live_action_or_shortcut(self):
        FakeColorService = importlib.import_module(
            "tests.integration.surfaces.test_presentation"
        ).FakeColorService
        _native_renderer_off = importlib.import_module(
            "tests.presentation.windows.test_mesh_view_window"
        )._native_renderer_off

        renderer = patch.object(OpenGLViewer, "_ensure_renderer", _native_renderer_off)
        renderer.start()
        self.addCleanup(renderer.stop)
        mesh_window = MeshViewWindow(FakeWindowIconProvider(), FakeColorService())
        self.addCleanup(lambda: delete(mesh_window) if isValid(mesh_window) else None)
        mesh_live = {
            shortcut.key().toString()
            for shortcut in mesh_window.findChildren(QtGui.QShortcut)
        }
        self.assertTrue(mesh_live)
        live = self._live_window_sequences() | mesh_live
        for entry in registry.SHORTCUT_ENTRIES:
            if entry.action_key is None:
                continue
            with self.subTest(entry=entry.entry_id):
                self.assertIn(
                    ShortcutManager.sequence(entry.action_key).toString(), live
                )
        declared_mesh = {
            ShortcutManager.sequence(entry.action_key).toString()
            for entry in registry.SHORTCUT_ENTRIES
            if entry.action_key is not None
        }
        self.assertEqual(mesh_live - declared_mesh, set())

    def test_the_dialog_shows_the_keys_of_the_live_actions(self):
        actions = self.window.menu_controller._actions
        dialog = KeyboardShortcutsDialog(None, actions)
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)
        shown = {(row[0], row[1]): row[2] for row in _rows(dialog)}
        checked = 0
        for entry in registry.SHORTCUT_ENTRIES:
            action = actions.get(entry.action_key) if entry.action_key else None
            if action is None:
                continue
            checked += 1
            with self.subTest(entry=entry.entry_id):
                self.assertEqual(
                    shown[(entry.category, entry.action)],
                    action.shortcut().toString(_NATIVE),
                )
        self.assertGreaterEqual(checked, 10)

    def test_help_lists_keyboard_shortcuts_before_about_and_opens_the_dialog(self):
        controller = self.window.menu_controller
        help_menu = controller._menus["help"]
        self.assertEqual(
            [action.text() for action in help_menu.actions()],
            [
                MENU_BUILDER_ACTION_KEYBOARD_SHORTCUTS,
                MENU_BUILDER_ACTION_ABOUT_OST_VISUALIZER,
            ],
        )
        action = controller._actions[ACTION_KEYBOARD_SHORTCUTS]
        self.assertIs(help_menu.actions()[0], action)
        self.assertTrue(action.shortcut().isEmpty())
        opened = []
        undo_action = controller._actions["undo"]
        original_undo = undo_action.shortcut()
        undo_action.setShortcut(QtGui.QKeySequence("Ctrl+Alt+U"))
        self.addCleanup(undo_action.setShortcut, original_undo)
        undo_label = registry.entry("edit.undo").action

        def fake_exec(dialog):
            undo_keys = [row[2] for row in _rows(dialog) if row[1] == undo_label]
            opened.append(
                (
                    type(dialog),
                    dialog.parent() is self.window,
                    len(_rows(dialog)),
                    undo_keys,
                )
            )
            return QtWidgets.QDialog.DialogCode.Rejected

        tab_changes = []
        self.window.tab_widget.currentChanged.connect(tab_changes.append)
        self.addCleanup(
            self.window.tab_widget.currentChanged.disconnect, tab_changes.append
        )
        before = self._window_state()

        with (
            patch.object(KeyboardShortcutsDialog, "exec", fake_exec),
            patch.object(
                AboutDialog, "exec", lambda dialog: opened.append(AboutDialog)
            ),
        ):
            action.trigger()
        self.assertEqual(
            opened,
            [
                (
                    KeyboardShortcutsDialog,
                    True,
                    len(registry.SHORTCUT_ENTRIES),
                    [QtGui.QKeySequence("Ctrl+Alt+U").toString(_NATIVE)],
                )
            ],
        )
        self.assertEqual(self._window_state(), before)
        self.assertEqual(tab_changes, [])

    def _window_state(self):
        actions = self.window.menu_controller._actions
        return (
            self.window.windowTitle(),
            self.window.tab_widget.currentIndex(),
            sorted(
                (key, action.isEnabled(), action.isChecked())
                for key, action in actions.items()
            ),
        )


if __name__ == "__main__":
    unittest.main()
