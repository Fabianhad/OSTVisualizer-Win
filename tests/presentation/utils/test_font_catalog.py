import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtGui, QtWidgets

from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.font_definition import FontDefinition
from ost_visualizer.presentation.utils import font_catalog
from ost_visualizer.presentation.utils.annotation_defaults import (
    set_annotation_styles_by_tool,
)
from ost_visualizer.presentation.utils.font_catalog import (
    installed_font_families,
    lossless_font_styles,
    qfont_from_resolved_definition,
    resolve_font_definition,
)


class FontCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in (
            "arial.ttf",
            "arialbd.ttf",
            "ariali.ttf",
            "arialbi.ttf",
            "verdana.ttf",
            "verdanab.ttf",
            "seguisb.ttf",
        ):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        set_annotation_styles_by_tool({}, Config())
        self.app.processEvents()

    def test_lossless_style_filter_and_missing_font_fallback(self):
        families = installed_font_families()
        self.assertTrue(any(family.casefold() == "arial" for family in families))
        styles = lossless_font_styles("Arial")
        self.assertIn("Regular", styles)
        self.assertIn("Bold", styles)
        self.assertNotIn("Narrow", styles)
        self.assertNotIn("Black", styles)
        mismatched_style = resolve_font_definition(
            FontDefinition("Arial", "Bold", 12, 400, False, False)
        )
        self.assertEqual(mismatched_style.style_name, "Regular")
        fallback = resolve_font_definition(
            FontDefinition(
                "Definitely Missing Family",
                "Definitely Missing Style",
                72,
                700,
                True,
                True,
            )
        )
        self.assertEqual(fallback.family.casefold(), "arial")
        self.assertEqual((fallback.weight, fallback.italic), (700, True))
        self.assertTrue(fallback.underline)
        self.assertEqual(fallback.point_size, 72)
        self.assertIn(fallback.style_name, lossless_font_styles(fallback.family))

    def test_installed_families_are_case_insensitively_sorted(self):
        families = installed_font_families()
        self.assertTrue(families)
        self.assertEqual(families, tuple(sorted(families, key=str.casefold)))
        with patch.object(
            QtGui.QFontDatabase,
            "families",
            return_value=["banana", "Cherry", "apple", "Banana2", "Apple2"],
        ):
            self.assertEqual(
                installed_font_families(),
                ("apple", "Apple2", "banana", "Banana2", "Cherry"),
            )

    def test_exact_installed_style_is_kept_and_family_case_is_normalized(self):
        resolved = resolve_font_definition(
            FontDefinition("arial", "bold italic", 24, 700, True, True)
        )
        self.assertEqual(
            resolved, FontDefinition("Arial", "Bold Italic", 24, 700, True, True)
        )
        italic = FontDefinition("Arial", "Italic", 12, 400, True, False)
        self.assertEqual(resolve_font_definition(italic), italic)

    def test_unrepresentable_weight_has_no_lossless_style(self):
        definition = FontDefinition("Arial", "Regular", 12, 550, False, False)
        with self.assertRaises(ValueError):
            resolve_font_definition(definition)

    def test_resolution_requires_gui_application(self):
        definition = FontDefinition("Arial", "Regular", 12, 400, False, False)
        with (
            patch.object(QtGui.QGuiApplication, "instance", return_value=None),
            self.assertRaises(RuntimeError),
        ):
            resolve_font_definition(definition)

    def test_resolved_definition_round_trips_to_matching_qfont(self):
        resolved = resolve_font_definition(
            FontDefinition("Arial", "Bold Italic", 18, 700, True, True)
        )
        font = qfont_from_resolved_definition(resolved)
        self.assertEqual(font.family(), "Arial")
        self.assertEqual(font.styleName(), "Bold Italic")
        self.assertEqual(font.pointSize(), 18)
        self.assertTrue(font.bold())
        self.assertTrue(font.italic())
        self.assertTrue(font.underline())

    def test_an_installed_family_is_kept_and_not_replaced_by_arial(self):
        regular = FontDefinition("Verdana", "Regular", 12, 400, False, True)
        bold = FontDefinition("Verdana", "Bold", 14, 700, False, False)
        self.assertEqual(resolve_font_definition(regular), regular)
        self.assertEqual(resolve_font_definition(bold), bold)

    def test_a_style_that_does_not_fit_the_weight_is_replaced_in_the_same_family(self):
        self.assertEqual(
            resolve_font_definition(
                FontDefinition("Verdana", "Bold", 12, 400, False, False)
            ),
            FontDefinition("Verdana", "Regular", 12, 400, False, False),
        )
        self.assertEqual(
            resolve_font_definition(
                FontDefinition("Verdana", "Unknown", 12, 700, False, False)
            ),
            FontDefinition("Verdana", "Bold", 12, 700, False, False),
        )

    def test_a_style_that_bold_and_italic_cannot_recreate_is_not_offered(self):
        family = "Verdana"
        with patch.object(
            font_catalog.QtGui.QFontDatabase,
            "styles",
            return_value=["Regular", "Semibold", "Bold"],
        ):
            real_font = QtGui.QFontDatabase.font

            def font(name, style, size):
                if style == "Semibold":
                    return real_font("Segoe UI Semibold", "Regular", size)
                return real_font(name, style, size)

            with patch.object(font_catalog.QtGui.QFontDatabase, "font", font):
                self.assertEqual(lossless_font_styles(family), ("Regular", "Bold"))

    def test_a_light_style_that_comes_back_as_regular_is_not_offered(self):
        real_font = QtGui.QFontDatabase.font

        def font(name, style, size):
            result = real_font(name, "Regular", size)
            result.setStyleName(style)
            return result

        def font_info(value):
            return SimpleNamespace(
                family=lambda: "Verdana",
                styleName=lambda: value.styleName() or "Regular",
            )

        with (
            patch.object(
                font_catalog.QtGui.QFontDatabase,
                "styles",
                return_value=["Light", "Regular"],
            ),
            patch.object(font_catalog.QtGui.QFontDatabase, "font", font),
            patch.object(font_catalog.QtGui, "QFontInfo", font_info),
        ):
            self.assertEqual(lossless_font_styles("Verdana"), ("Regular",))
