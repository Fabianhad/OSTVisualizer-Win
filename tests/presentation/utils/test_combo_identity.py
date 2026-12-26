import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QComboBox
from shiboken6 import delete

from ost_visualizer.presentation.utils.combo_identity import (
    AmbiguousComboIdentityError,
    resolve_editable_combo_uid,
)


class ResolveEditableComboUidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.addItem("Area", "first")
        self.combo.addItem("Area", "second")
        self.combo.addItem(" Unique ", "unique")
        self.addCleanup(delete, self.combo)

    def test_selected_duplicate_retains_its_exact_uid(self):
        for index, uid in ((0, "first"), (1, "second")):
            with self.subTest(index=index):
                self.combo.setCurrentIndex(index)
                self.assertEqual(resolve_editable_combo_uid(self.combo), uid)

    def test_selected_item_retyped_to_another_label_resolves_the_typed_label(self):
        self.combo.setCurrentIndex(1)
        self.combo.setEditText("unique")
        self.assertEqual(resolve_editable_combo_uid(self.combo), "unique")

    def test_unselected_duplicate_text_is_rejected(self):
        self.combo.setCurrentIndex(-1)
        self.combo.setEditText(" area ")
        with self.assertRaises(AmbiguousComboIdentityError) as raised:
            resolve_editable_combo_uid(self.combo)
        self.assertEqual(
            str(raised.exception),
            '"area" matches more than one item. Select the intended item from the '
            "list.",
        )

    def test_unique_typed_label_resolves_case_and_whitespace(self):
        self.combo.setCurrentIndex(-1)
        self.combo.setEditText("UNIQUE")
        self.assertEqual(resolve_editable_combo_uid(self.combo), "unique")

    def test_empty_or_unrecognized_draft_does_not_reuse_previous_uid(self):
        for text in ("", "   ", "missing"):
            with self.subTest(text=text):
                self.combo.setCurrentIndex(0)
                self.combo.setEditText(text)
                self.assertIsNone(resolve_editable_combo_uid(self.combo))

    def test_a_cleared_field_does_not_pick_an_item_without_a_name(self):
        self.combo.addItem("  ", "nameless")
        for index in (2, -1):
            with self.subTest(index=index):
                self.combo.setCurrentIndex(index)
                self.combo.setEditText("")
                self.assertIsNone(resolve_editable_combo_uid(self.combo))
