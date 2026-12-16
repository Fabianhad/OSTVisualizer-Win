import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets

from ost_visualizer.domain.entities.config import Config
from ost_visualizer.presentation import texts
from ost_visualizer.presentation.utils.palette_themes import (
    DARK_PALETTE_THEMES,
    LIGHT_PALETTE_THEMES,
    build_palette,
    palette_overrides,
    palette_theme,
)
from ost_visualizer.presentation.utils.vendor.qt_themes.theme_colors import (
    THEME_FILES,
)

Group = QtGui.QPalette.ColorGroup
Role = QtGui.QPalette.ColorRole
GROUPS = (Group.Active, Group.Inactive, Group.Disabled)
ROLES = tuple(role for role in Role if role not in (Role.NoRole, Role.NColorRoles))
THEME_COLORS = {name: json.loads(text) for name, text in THEME_FILES.items()}
OPAQUE = 255
SRGB_LINEAR_THRESHOLD = 0.04045
HIGHLIGHT_VALUE_SPLIT = 0.5
# A Window and Base below this relative luminance (sRGB mid gray, L* 50) is dark.
DARK_LUMINANCE = 0.18
# WCAG 2.x contrast: 4.5:1 for normal text, 3:1 for disabled, placeholder and
# other secondary text. Below 3:1 primary text is unusable and gets an override.
NORMAL_TEXT = 4.5
SECONDARY_TEXT = 3.0
PRIMARY_PAIRS = (
    ("text on base", Group.Active, Role.Text, Role.Base),
    ("window text on window", Group.Active, Role.WindowText, Role.Window),
    ("button text on button", Group.Active, Role.ButtonText, Role.Button),
    ("selected text", Group.Active, Role.HighlightedText, Role.Highlight),
    ("inactive selected text", Group.Inactive, Role.HighlightedText, Role.Highlight),
    ("tooltip text", Group.Inactive, Role.ToolTipText, Role.ToolTipBase),
    ("link on base", Group.Active, Role.Link, Role.Base),
)
# Text, the icons tinted from it and the arrows Qt draws with it are pure white
# on a dark theme and pure black on a light one, in active and inactive windows.
PURE_WHITE = "#ffffff"
PURE_BLACK = "#000000"
PURE_TEXT_CELLS = (
    *(
        (group, role)
        for group in (Group.Active, Group.Inactive)
        for role in (Role.WindowText, Role.Text, Role.ButtonText, Role.ToolTipText)
    ),
    (Group.Inactive, Role.HighlightedText),
)
SECONDARY_PAIRS = (
    ("disabled text on base", Group.Disabled, Role.Text, Role.Base),
    ("disabled window text", Group.Disabled, Role.WindowText, Role.Window),
    ("disabled button text", Group.Disabled, Role.ButtonText, Role.Button),
    ("placeholder on base", Group.Active, Role.PlaceholderText, Role.Base),
    ("inactive link on base", Group.Inactive, Role.Link, Role.Base),
    ("disabled selected text", Group.Disabled, Role.HighlightedText, Role.Highlight),
)
# Pairs that stay below their threshold with the upstream colors, kept as upstream
# wrote them and reported for a decision (none is primary text below 3:1). In
# every theme the disabled selection and the dimmed link of an inactive window
# (surface1) are below 3:1.
REPORTED_IN_EVERY_THEME = ("disabled selected text", "inactive link on base")
REPORTED_BELOW_THRESHOLD = frozenset(
    {
        *(
            (theme_id, pair)
            for theme_id in Config.PALETTE_THEMES
            for pair in REPORTED_IN_EVERY_THEME
        ),
        ("atom_one", "disabled button text"),
        ("atom_one", "disabled text on base"),
        ("atom_one", "disabled window text"),
        ("catppuccin_latte", "disabled button text"),
        ("catppuccin_latte", "disabled text on base"),
        ("catppuccin_latte", "disabled window text"),
        ("catppuccin_latte", "link on base"),
        ("catppuccin_latte", "selected text"),
        ("modern_dark", "disabled button text"),
        ("modern_dark", "disabled text on base"),
        ("modern_dark", "disabled window text"),
    }
)
# Pure white on a dark theme, pure black on a light one (PURE_TEXT_CELLS).
FOREGROUND_CELL = "foreground"
EVERY_THEME_OVERRIDE_CELLS = dict.fromkeys(PURE_TEXT_CELLS, FOREGROUND_CELL)
# Every cell where the app differs from the qt-themes mapping, written out here
# independently of palette_themes.py: a theme color key, or the exact color of
# a lightness-adjusted one. Any other cell of any theme must equal the mapping.
OVERRIDE_CELLS = {
    "atom_one": {
        (Group.Disabled, Role.ToolTipText): "text",
        (Group.Active, Role.PlaceholderText): "#798191",
        (Group.Inactive, Role.PlaceholderText): "#798191",
    },
    "blender": {(Group.Active, Role.HighlightedText): FOREGROUND_CELL},
    "catppuccin_latte": {
        (Group.Active, Role.PlaceholderText): "#7b7f93",
        (Group.Inactive, Role.PlaceholderText): "#7b7f93",
    },
    **{
        theme_id: {
            (Group.Active, Role.HighlightedText): FOREGROUND_CELL,
            (Group.Active, Role.Link): FOREGROUND_CELL,
            (Group.Active, Role.LinkVisited): FOREGROUND_CELL,
        }
        for theme_id in ("github_light", "modern_light")
    },
}
# The pairs the 2026-12-16 contrast round lifted, with the threshold each must
# meet and the theme color each one started from.
LIFTED_PAIRS = (
    (
        "atom_one",
        "placeholder on base",
        SECONDARY_TEXT,
        Role.PlaceholderText,
        "overlay1",
    ),
    (
        "catppuccin_latte",
        "placeholder on base",
        SECONDARY_TEXT,
        Role.PlaceholderText,
        "overlay1",
    ),
    ("blender", "selected text", NORMAL_TEXT, Role.HighlightedText, "mantle"),
)
# A placeholder aims at about 3.5:1: readable, yet still lighter than text.
PLACEHOLDER_CONTRAST_RANGE = (3.3, 3.8)
HUE_TOLERANCE_DEGREES = 2
SATURATION_TOLERANCE = 0.03
DEGREES = 360


def relative_luminance(color):
    def linear(channel):
        if channel <= SRGB_LINEAR_THRESHOLD:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(color.redF())
        + 0.7152 * linear(color.greenF())
        + 0.0722 * linear(color.blueF())
    )


def contrast(first, second):
    lighter, darker = sorted(
        (relative_luminance(first), relative_luminance(second)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def upstream_palette(colors):
    """qt_themes.update_palette 0.4.1, ported line by line as the reference."""

    colors = {key: QtGui.QColor(value) for key, value in colors.items()}
    palette = QtGui.QPalette()
    highlighted = colors["primary"]
    highlighted_text = (
        colors["mantle"]
        if highlighted.valueF() > HIGHLIGHT_VALUE_SPLIT
        else colors["text"]
    )
    hue, saturation, value, alpha = colors["text"].getHsvF()
    bright = QtGui.QColor.fromHsvF(hue, saturation, 1 - value, alpha)
    if colors["text"].value() > colors["base"].value():
        palette.setColor(Role.Base, colors["mantle"])
        palette.setColor(Role.AlternateBase, colors["base"])
    else:
        palette.setColor(Role.Base, colors["crust"])
        palette.setColor(Role.AlternateBase, colors["mantle"])
    for role, color in (
        (Role.Window, colors["base"]),
        (Role.WindowText, colors["text"]),
        (Role.PlaceholderText, colors["overlay1"]),
        (Role.Text, colors["text"]),
        (Role.Button, colors["base"]),
        (Role.ButtonText, colors["text"]),
        (Role.BrightText, bright),
        (Role.ToolTipBase, colors["mantle"]),
        (Role.ToolTipText, colors["overlay2"]),
        (Role.Highlight, highlighted),
        (Role.HighlightedText, highlighted_text),
        (Role.Link, colors["secondary"]),
        (Role.LinkVisited, colors["secondary"]),
        (Role.Light, colors["crust"]),
        (Role.Midlight, colors["mantle"]),
        (Role.Mid, colors["surface0"]),
        (Role.Dark, colors["surface1"]),
        (Role.Shadow, colors["overlay0"]),
    ):
        palette.setColor(role, color)
    for group, role, key in (
        (Group.Inactive, Role.Highlight, "surface1"),
        (Group.Inactive, Role.Link, "surface1"),
        (Group.Inactive, Role.LinkVisited, "surface1"),
        (Group.Disabled, Role.WindowText, "overlay1"),
        (Group.Disabled, Role.Base, "base"),
        (Group.Disabled, Role.AlternateBase, "base"),
        (Group.Disabled, Role.Text, "overlay1"),
        (Group.Disabled, Role.PlaceholderText, "overlay1"),
        (Group.Disabled, Role.Button, "base"),
        (Group.Disabled, Role.ButtonText, "overlay1"),
        (Group.Disabled, Role.BrightText, "mantle"),
        (Group.Disabled, Role.Highlight, "surface2"),
        (Group.Disabled, Role.HighlightedText, "surface0"),
        (Group.Disabled, Role.Link, "surface0"),
        (Group.Disabled, Role.LinkVisited, "surface0"),
    ):
        palette.setColor(group, role, colors[key])
    palette.setColor(Role.Accent, colors["secondary"])
    palette.setColor(Group.Inactive, Role.Accent, colors["surface1"])
    palette.setColor(Group.Disabled, Role.Accent, colors["surface2"])
    return palette


def expected_cell(theme_id, group, role):
    cells = {**EVERY_THEME_OVERRIDE_CELLS, **OVERRIDE_CELLS.get(theme_id, {})}
    value = cells.get((group, role))
    if value is None:
        return None
    if value == FOREGROUND_CELL:
        return PURE_WHITE if palette_theme(theme_id).dark else PURE_BLACK
    if value.startswith("#"):
        return value
    return THEME_COLORS[theme_id][value].lower()


def pair(label):
    return next(p for p in PRIMARY_PAIRS + SECONDARY_PAIRS if p[0] == label)


def every_theme():
    return DARK_PALETTE_THEMES + LIGHT_PALETTE_THEMES


def below_threshold():
    failures = {}
    for theme in every_theme():
        palette = build_palette(theme.theme_id)
        for pairs, threshold in (
            (PRIMARY_PAIRS, NORMAL_TEXT),
            (SECONDARY_PAIRS, SECONDARY_TEXT),
        ):
            for label, group, foreground, background in pairs:
                ratio = contrast(
                    palette.color(group, foreground), palette.color(group, background)
                )
                if ratio < threshold:
                    failures[(theme.theme_id, label)] = round(ratio, 2)
    return failures


class PaletteThemeDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_bundled_theme_is_offered_once_with_a_unique_id_and_name(self):
        ids = [theme.theme_id for theme in every_theme()]
        names = [theme.name for theme in every_theme()]
        self.assertEqual(len(ids), 14)
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(set(ids), set(THEME_COLORS))
        self.assertEqual(set(ids), set(Config.PALETTE_THEMES))
        self.assertFalse(set(ids) & {"system", "dark", "light"})
        text_values = {value for name, value in vars(texts).items() if name.isupper()}
        for theme in every_theme():
            with self.subTest(theme=theme.theme_id):
                self.assertIn(theme.name, text_values)
                self.assertIs(palette_theme(theme.theme_id), theme)
        self.assertIsNone(palette_theme("system"))
        self.assertIsNone(palette_theme("neon"))

    def test_text_is_pure_white_on_dark_themes_and_pure_black_on_light_ones(self):
        for theme in every_theme():
            expected = PURE_WHITE if theme.dark else PURE_BLACK
            palette = build_palette(theme.theme_id)
            for group, role in PURE_TEXT_CELLS:
                with self.subTest(theme=theme.theme_id, group=group, role=role):
                    self.assertEqual(palette.color(group, role).name(), expected)

    def test_each_group_is_listed_by_name(self):
        for group in (DARK_PALETTE_THEMES, LIGHT_PALETTE_THEMES):
            names = [theme.name for theme in group]
            self.assertEqual(names, sorted(names, key=str.casefold))

    def test_dark_or_light_follows_the_window_and_base_luminance(self):
        for theme in every_theme():
            with self.subTest(theme=theme.theme_id):
                palette = build_palette(theme.theme_id)
                luminances = [
                    relative_luminance(palette.color(Group.Active, role))
                    for role in (Role.Window, Role.Base)
                ]
                if theme.dark:
                    self.assertLess(max(luminances), DARK_LUMINANCE)
                    self.assertIn(theme, DARK_PALETTE_THEMES)
                else:
                    self.assertGreater(min(luminances), DARK_LUMINANCE)
                    self.assertIn(theme, LIGHT_PALETTE_THEMES)

    def test_every_role_of_every_group_has_an_opaque_valid_color(self):
        self.assertEqual(len(ROLES), 21)
        for theme in every_theme():
            palette = build_palette(theme.theme_id)
            for group in GROUPS:
                for role in ROLES:
                    with self.subTest(theme=theme.theme_id, group=group, role=role):
                        self.assertTrue(palette.isBrushSet(group, role))
                        color = palette.color(group, role)
                        self.assertTrue(color.isValid())
                        self.assertEqual(color.alpha(), OPAQUE)

    def test_building_a_palette_reads_only_its_own_theme(self):
        with patch(
            "ost_visualizer.presentation.utils.palette_themes.json.loads",
            wraps=json.loads,
        ) as loads:
            build_palette("nord")
        loads.assert_called_once_with(THEME_FILES["nord"])

    def test_the_palette_does_not_depend_on_the_palette_before_it(self):
        original = QtGui.QPalette(self.app.palette())
        self.addCleanup(self.app.setPalette, original)
        first = build_palette("nord")
        self.app.setPalette(build_palette("github_light"))
        self.assertEqual(build_palette("nord"), first)

    def test_only_the_documented_overrides_differ_from_the_qt_themes_mapping(self):
        for theme in every_theme():
            with self.subTest(theme=theme.theme_id):
                ours = build_palette(theme.theme_id)
                upstream = upstream_palette(THEME_COLORS[theme.theme_id])
                differences = {
                    (group, role)
                    for group in GROUPS
                    for role in ROLES
                    if ours.color(group, role) != upstream.color(group, role)
                }
                for group in GROUPS:
                    for role in ROLES:
                        expected = expected_cell(theme.theme_id, group, role)
                        if expected is None:
                            expected = upstream.color(group, role).name()
                        self.assertEqual(
                            ours.color(group, role).name(),
                            expected,
                            f"{group.name} {role.name}",
                        )
                # An override that names the color the mapping already gives
                # (pure text in Blender and Modern Light) changes nothing.
                documented = {
                    (group, override.role)
                    for override in palette_overrides(theme.theme_id)
                    for group in override.groups
                    if expected_cell(theme.theme_id, group, override.role)
                    != upstream.color(group, override.role).name()
                }
                self.assertEqual(differences, documented)


class PaletteThemeContrastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_no_theme_has_primary_text_below_three_to_one(self):
        for theme in every_theme():
            palette = build_palette(theme.theme_id)
            for label, group, foreground, background in PRIMARY_PAIRS:
                with self.subTest(theme=theme.theme_id, pair=label):
                    self.assertGreaterEqual(
                        contrast(
                            palette.color(group, foreground),
                            palette.color(group, background),
                        ),
                        SECONDARY_TEXT,
                    )

    def test_the_pairs_below_their_threshold_are_the_reported_ones(self):
        self.assertEqual(set(below_threshold()), REPORTED_BELOW_THRESHOLD)

    def test_each_lifted_pair_meets_its_threshold(self):
        for theme_id, label, threshold, role, _source in LIFTED_PAIRS:
            with self.subTest(theme=theme_id, pair=label):
                _label, group, foreground, background = pair(label)
                palette = build_palette(theme_id)
                ratio = contrast(
                    palette.color(group, foreground), palette.color(group, background)
                )
                self.assertGreaterEqual(ratio, threshold)
                if role == Role.PlaceholderText:
                    low, high = PLACEHOLDER_CONTRAST_RANGE
                    self.assertTrue(low <= ratio <= high, round(ratio, 2))

    def test_each_lifted_color_keeps_the_hue_of_the_theme_color_it_came_from(self):
        for theme_id, label, _threshold, role, source in LIFTED_PAIRS:
            with self.subTest(theme=theme_id, pair=label):
                original = QtGui.QColor(THEME_COLORS[theme_id][source])
                lifted = build_palette(theme_id).color(Group.Active, role)
                self.assertNotEqual(lifted.name(), original.name())
                original_hue, original_saturation, original_lightness, _ = (
                    original.getHslF()
                )
                hue, saturation, lightness, _ = lifted.getHslF()
                self.assertNotAlmostEqual(lightness, original_lightness, places=2)
                if original_hue < 0:
                    self.assertLess(hue, 0)
                    continue
                distance = abs(hue - original_hue) * DEGREES
                self.assertLessEqual(
                    min(distance, DEGREES - distance), HUE_TOLERANCE_DEGREES
                )
                self.assertAlmostEqual(
                    saturation, original_saturation, delta=SATURATION_TOLERANCE
                )


if __name__ == "__main__":
    unittest.main()
