import os
import unittest
from collections import Counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.presentation.managers import shortcut_registry as registry
from ost_visualizer.presentation.managers.shortcut_manager import (
    ShortcutId,
    ShortcutManager,
)

_NATIVE = QtGui.QKeySequence.SequenceFormat.NativeText


class ShortcutRegistryShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_entry_has_a_unique_id_a_known_category_and_texts(self):
        ids = [entry.entry_id for entry in registry.SHORTCUT_ENTRIES]
        self.assertEqual([i for i, n in Counter(ids).items() if n > 1], [])
        for entry in registry.SHORTCUT_ENTRIES:
            with self.subTest(entry=entry.entry_id):
                self.assertIn(entry.category, registry.CATEGORY_ORDER)
                self.assertTrue(entry.action.strip())
                self.assertTrue(entry.context.strip())
                self.assertTrue(registry.display_keys(entry).strip())

    def test_every_category_has_entries_and_gestures_have_their_own(self):
        used = {entry.category for entry in registry.SHORTCUT_ENTRIES}
        self.assertEqual(used, set(registry.CATEGORY_ORDER))
        for entry in registry.SHORTCUT_ENTRIES:
            with self.subTest(entry=entry.entry_id):
                self.assertEqual(
                    entry.gesture, entry.category in registry.GESTURE_CATEGORIES
                )

    def test_every_action_shortcut_is_declared_once(self):
        declared = Counter(
            entry.action_key
            for entry in registry.SHORTCUT_ENTRIES
            if entry.action_key is not None
        )
        self.assertEqual(set(declared), {shortcut.value for shortcut in ShortcutId})
        self.assertEqual([key for key, n in declared.items() if n > 1], [])

    def test_no_key_is_bound_twice_in_the_same_context(self):
        seen = Counter(
            (registry.display_keys(entry), entry.context)
            for entry in registry.SHORTCUT_ENTRIES
        )
        self.assertEqual([pair for pair, n in seen.items() if n > 1], [])

    def test_handler_keys_match_the_action_sequence_they_stand_for(self):
        for entry in registry.SHORTCUT_ENTRIES:
            if entry.action_key is None or entry.key is None:
                continue
            with self.subTest(entry=entry.entry_id):
                combination = QtCore.QKeyCombination(entry.modifiers, entry.key)
                self.assertEqual(
                    QtGui.QKeySequence(combination),
                    ShortcutManager.sequence(entry.action_key),
                )

    def test_keys_are_shown_as_platform_text(self):
        undo = registry.entry("edit.undo")
        self.assertEqual(
            registry.display_keys(undo),
            QtGui.QKeySequence("Ctrl+Z").toString(_NATIVE),
        )
        rotate = registry.entry("tools.rotate")
        self.assertEqual(
            registry.display_keys(rotate),
            QtGui.QKeySequence("Ctrl+R").toString(_NATIVE),
        )
        self.assertEqual(
            registry.display_keys(registry.entry("tools.slope_rotate")),
            QtGui.QKeySequence("Ctrl+Shift+R").toString(_NATIVE),
        )

    def test_a_live_action_overrides_the_declared_sequence(self):
        action = QtGui.QAction("Undo")
        action.setShortcut(QtGui.QKeySequence("Ctrl+Alt+U"))
        self.assertEqual(
            registry.display_keys(registry.entry("edit.undo"), {"undo": action}),
            QtGui.QKeySequence("Ctrl+Alt+U").toString(_NATIVE),
        )

    def test_every_shown_text_is_a_texts_constant(self):
        from ost_visualizer.presentation import texts

        values = {value for value in vars(texts).values() if isinstance(value, str)}
        for entry in registry.SHORTCUT_ENTRIES:
            with self.subTest(entry=entry.entry_id):
                for text in (entry.category, entry.action, entry.context):
                    self.assertIn(text, values)
                if entry.keys_label is not None:
                    self.assertIn(entry.keys_label, values)

    def test_the_registry_source_holds_no_literal_text_but_entry_ids(self):
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(registry))
        literals = []
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("_action", "_key", "_labelled")
            ):
                continue
            literals.extend(
                (node.lineno, argument.value)
                for argument in node.args[1:]
                if isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
            )
        self.assertEqual(literals, [])

    def test_the_overlay_alignment_keys_are_listed_for_the_align_tool(self):
        from ost_visualizer.presentation import texts

        entries = {
            entry_id: registry.entry(entry_id)
            for entry_id in (
                "tools.apply_overlay_alignment",
                "tools.apply_overlay_alignment_keypad",
                "tools.remove_alignment_point",
            )
        }
        for entry in entries.values():
            self.assertEqual(
                entry.category, registry.SHORTCUTS_LABEL_CATEGORY_TAKEOFFS_AND_TOOLS
            )
            self.assertEqual(
                entry.context, texts.SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ALIGNING_OVERLAY
            )
        self.assertEqual(
            entries["tools.apply_overlay_alignment"].action,
            texts.SHORTCUTS_LABEL_ACTION_APPLY_OVERLAY_ALIGNMENT,
        )
        self.assertEqual(
            entries["tools.remove_alignment_point"].action,
            texts.SHORTCUTS_LABEL_ACTION_REMOVE_LAST_ALIGNMENT_POINT,
        )
        self.assertEqual(
            entries["tools.remove_alignment_point"].handler_keys,
            ("KEY_REMOVE_ALIGNMENT_POINT",),
        )

    def test_handler_key_constants_keep_their_keys(self):
        Key = QtCore.Qt.Key
        self.assertEqual(registry.KEY_CANCEL, Key.Key_Escape)
        self.assertEqual(registry.KEY_CLOSE_POPUP, Key.Key_Escape)
        self.assertEqual(registry.KEY_CANCEL_PATH_EDIT, Key.Key_Escape)
        self.assertEqual(registry.KEY_DELETE_SELECTION, Key.Key_Delete)
        self.assertEqual(registry.KEY_UNDO, Key.Key_Z)
        self.assertEqual(registry.KEY_REDO, Key.Key_Y)
        self.assertEqual(registry.KEY_COPY, Key.Key_C)
        self.assertEqual(registry.KEY_PASTE, Key.Key_V)
        self.assertEqual(registry.KEY_DUPLICATE, Key.Key_D)
        self.assertEqual(registry.KEY_SELECT_ALL, Key.Key_A)
        self.assertEqual(registry.KEY_ROTATE, Key.Key_R)
        self.assertEqual(registry.KEY_ZOOM_MODIFIER, Key.Key_Control)
        self.assertEqual(registry.KEY_APPLY_OVERLAY_ALIGNMENT, Key.Key_Return)
        self.assertEqual(registry.KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD, Key.Key_Enter)
        self.assertEqual(registry.KEY_REMOVE_ALIGNMENT_POINT, Key.Key_Backspace)
        self.assertEqual(
            registry.NUDGE_KEYS,
            frozenset({Key.Key_Left, Key.Key_Right, Key.Key_Up, Key.Key_Down}),
        )


if __name__ == "__main__":
    unittest.main()
