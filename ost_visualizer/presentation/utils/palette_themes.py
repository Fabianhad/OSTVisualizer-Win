import json
from typing import NamedTuple

from PySide6 import QtGui

from ...domain.entities.config import Config
from ..texts import (
    MENU_BUILDER_ACTION_THEME_ATOM_ONE,
    MENU_BUILDER_ACTION_THEME_BLENDER,
    MENU_BUILDER_ACTION_THEME_CATPPUCCIN_FRAPPE,
    MENU_BUILDER_ACTION_THEME_CATPPUCCIN_LATTE,
    MENU_BUILDER_ACTION_THEME_CATPPUCCIN_MACCHIATO,
    MENU_BUILDER_ACTION_THEME_CATPPUCCIN_MOCHA,
    MENU_BUILDER_ACTION_THEME_DRACULA,
    MENU_BUILDER_ACTION_THEME_GITHUB_DARK,
    MENU_BUILDER_ACTION_THEME_GITHUB_LIGHT,
    MENU_BUILDER_ACTION_THEME_MODERN_DARK,
    MENU_BUILDER_ACTION_THEME_MODERN_LIGHT,
    MENU_BUILDER_ACTION_THEME_MONOKAI,
    MENU_BUILDER_ACTION_THEME_NORD,
    MENU_BUILDER_ACTION_THEME_ONE_DARK_TWO,
)
from .vendor.qt_themes.theme_colors import THEME_FILES

Group = QtGui.QPalette.ColorGroup
Role = QtGui.QPalette.ColorRole
_HIGHLIGHT_VALUE_SPLIT = 0.5
FOREGROUND = "foreground"
_DARK_FOREGROUND = "#ffffff"
_LIGHT_FOREGROUND = "#000000"


class PaletteTheme(NamedTuple):
    theme_id: str
    name: str
    dark: bool


class PaletteOverride(NamedTuple):
    role: QtGui.QPalette.ColorRole
    groups: tuple[QtGui.QPalette.ColorGroup, ...]
    color: str
    lightness: float | None = None


DARK_PALETTE_THEMES = (
    PaletteTheme(Config.THEME_ATOM_ONE, MENU_BUILDER_ACTION_THEME_ATOM_ONE, True),
    PaletteTheme(Config.THEME_BLENDER, MENU_BUILDER_ACTION_THEME_BLENDER, True),
    PaletteTheme(
        Config.THEME_CATPPUCCIN_FRAPPE,
        MENU_BUILDER_ACTION_THEME_CATPPUCCIN_FRAPPE,
        True,
    ),
    PaletteTheme(
        Config.THEME_CATPPUCCIN_MACCHIATO,
        MENU_BUILDER_ACTION_THEME_CATPPUCCIN_MACCHIATO,
        True,
    ),
    PaletteTheme(
        Config.THEME_CATPPUCCIN_MOCHA, MENU_BUILDER_ACTION_THEME_CATPPUCCIN_MOCHA, True
    ),
    PaletteTheme(Config.THEME_DRACULA, MENU_BUILDER_ACTION_THEME_DRACULA, True),
    PaletteTheme(Config.THEME_GITHUB_DARK, MENU_BUILDER_ACTION_THEME_GITHUB_DARK, True),
    PaletteTheme(Config.THEME_MODERN_DARK, MENU_BUILDER_ACTION_THEME_MODERN_DARK, True),
    PaletteTheme(Config.THEME_MONOKAI, MENU_BUILDER_ACTION_THEME_MONOKAI, True),
    PaletteTheme(Config.THEME_NORD, MENU_BUILDER_ACTION_THEME_NORD, True),
    PaletteTheme(
        Config.THEME_ONE_DARK_TWO, MENU_BUILDER_ACTION_THEME_ONE_DARK_TWO, True
    ),
)
LIGHT_PALETTE_THEMES = (
    PaletteTheme(
        Config.THEME_CATPPUCCIN_LATTE, MENU_BUILDER_ACTION_THEME_CATPPUCCIN_LATTE, False
    ),
    PaletteTheme(
        Config.THEME_GITHUB_LIGHT, MENU_BUILDER_ACTION_THEME_GITHUB_LIGHT, False
    ),
    PaletteTheme(
        Config.THEME_MODERN_LIGHT, MENU_BUILDER_ACTION_THEME_MODERN_LIGHT, False
    ),
)
_THEMES = {
    theme.theme_id: theme for theme in DARK_PALETTE_THEMES + LIGHT_PALETTE_THEMES
}

_ACTIVE_AND_INACTIVE = (Group.Active, Group.Inactive)
_EVERY_THEME_OVERRIDES = (
    *(
        PaletteOverride(role, _ACTIVE_AND_INACTIVE, FOREGROUND)
        for role in (Role.WindowText, Role.Text, Role.ButtonText, Role.ToolTipText)
    ),
    PaletteOverride(Role.HighlightedText, (Group.Inactive,), FOREGROUND),
)
_THEME_OVERRIDES = {
    Config.THEME_ATOM_ONE: (
        PaletteOverride(Role.ToolTipText, (Group.Disabled,), "text"),
        PaletteOverride(Role.PlaceholderText, _ACTIVE_AND_INACTIVE, "overlay1", 0.52),
    ),
    Config.THEME_BLENDER: (
        PaletteOverride(Role.HighlightedText, (Group.Active,), FOREGROUND),
    ),
    Config.THEME_CATPPUCCIN_LATTE: (
        PaletteOverride(Role.PlaceholderText, _ACTIVE_AND_INACTIVE, "overlay1", 0.53),
    ),
    Config.THEME_GITHUB_LIGHT: (
        PaletteOverride(Role.HighlightedText, (Group.Active,), FOREGROUND),
        PaletteOverride(Role.Link, (Group.Active,), FOREGROUND),
        PaletteOverride(Role.LinkVisited, (Group.Active,), FOREGROUND),
    ),
    Config.THEME_MODERN_LIGHT: (
        PaletteOverride(Role.HighlightedText, (Group.Active,), FOREGROUND),
        PaletteOverride(Role.Link, (Group.Active,), FOREGROUND),
        PaletteOverride(Role.LinkVisited, (Group.Active,), FOREGROUND),
    ),
}
_GROUP_COLORS = (
    (Group.Inactive, Role.Highlight, "surface1"),
    (Group.Inactive, Role.Link, "surface1"),
    (Group.Inactive, Role.LinkVisited, "surface1"),
    (Group.Inactive, Role.Accent, "surface1"),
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
    (Group.Disabled, Role.Accent, "surface2"),
)


def palette_theme(theme_id: str) -> PaletteTheme | None:
    return _THEMES.get(theme_id)


def palette_overrides(theme_id: str) -> tuple[PaletteOverride, ...]:
    return _EVERY_THEME_OVERRIDES + _THEME_OVERRIDES.get(theme_id, ())


def build_palette(theme_id: str) -> QtGui.QPalette:
    colors = {
        key: QtGui.QColor(value)
        for key, value in json.loads(THEME_FILES[theme_id]).items()
    }
    dark = _THEMES[theme_id].dark
    colors[FOREGROUND] = QtGui.QColor(_DARK_FOREGROUND if dark else _LIGHT_FOREGROUND)
    palette = QtGui.QPalette()
    for role, color in _every_group_colors(colors, dark):
        palette.setColor(role, color)
    for group, role, key in _GROUP_COLORS:
        palette.setColor(group, role, colors[key])
    for override in palette_overrides(theme_id):
        color = _override_color(colors[override.color], override.lightness)
        for group in override.groups:
            palette.setColor(group, override.role, color)
    return palette


def _override_color(color, lightness):
    if lightness is None:
        return color
    hue, saturation, _lightness, alpha = color.getHslF()
    return QtGui.QColor.fromHslF(hue, saturation, lightness, alpha).toRgb()


def _every_group_colors(colors, dark):
    light_highlight = colors["primary"].valueF() > _HIGHLIGHT_VALUE_SPLIT
    highlighted_text = colors["mantle"] if light_highlight else colors["text"]
    hue, saturation, value, alpha = colors["text"].getHsvF()
    bright_text = QtGui.QColor.fromHsvF(hue, saturation, 1 - value, alpha)
    if dark:
        base, alternate_base = colors["mantle"], colors["base"]
    else:
        base, alternate_base = colors["crust"], colors["mantle"]
    return (
        (Role.Base, base),
        (Role.AlternateBase, alternate_base),
        (Role.Window, colors["base"]),
        (Role.WindowText, colors["text"]),
        (Role.PlaceholderText, colors["overlay1"]),
        (Role.Text, colors["text"]),
        (Role.Button, colors["base"]),
        (Role.ButtonText, colors["text"]),
        (Role.BrightText, bright_text),
        (Role.ToolTipBase, colors["mantle"]),
        (Role.ToolTipText, colors["overlay2"]),
        (Role.Highlight, colors["primary"]),
        (Role.HighlightedText, highlighted_text),
        (Role.Link, colors["secondary"]),
        (Role.LinkVisited, colors["secondary"]),
        (Role.Light, colors["crust"]),
        (Role.Midlight, colors["mantle"]),
        (Role.Mid, colors["surface0"]),
        (Role.Dark, colors["surface1"]),
        (Role.Shadow, colors["overlay0"]),
        (Role.Accent, colors["secondary"]),
    )
