import hashlib
import json
import re
import unittest

from ost_visualizer.presentation.utils.vendor.qt_themes.theme_colors import (
    THEME_FILES,
)

THEME_COLORS = {name: json.loads(text) for name, text in THEME_FILES.items()}
# SHA-256 of the 14 qt_themes/themes/*.json files of qt-themes 0.4.1 (commit
# 507f43a), parsed and dumped with sorted keys. A change to any color, name or
# key changes it: vendored colors are updated from upstream, never by hand.
UPSTREAM_DIGEST = "eb87dc4c438b54b86dfdf6496e0afb9551314e8d39c6e3b9162190de5468ab5e"
COLOR_KEYS = frozenset(
    {
        "primary",
        "secondary",
        "magenta",
        "red",
        "orange",
        "yellow",
        "green",
        "cyan",
        "blue",
        "text",
        "subtext1",
        "subtext0",
        "overlay2",
        "overlay1",
        "overlay0",
        "surface2",
        "surface1",
        "surface0",
        "base",
        "mantle",
        "crust",
    }
)
HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


class ThemeColorsTests(unittest.TestCase):
    def test_the_colors_are_the_upstream_files_unchanged(self):
        dumped = json.dumps(THEME_COLORS, sort_keys=True).encode()
        self.assertEqual(hashlib.sha256(dumped).hexdigest(), UPSTREAM_DIGEST)

    def test_every_theme_defines_every_color_as_six_digit_hex(self):
        self.assertEqual(len(THEME_COLORS), 14)
        for name, colors in THEME_COLORS.items():
            with self.subTest(theme=name):
                self.assertEqual(set(colors), COLOR_KEYS)
                for key, value in colors.items():
                    self.assertRegex(value, HEX_COLOR, key)
                    self.assertEqual(len(value), 7)


if __name__ == "__main__":
    unittest.main()
