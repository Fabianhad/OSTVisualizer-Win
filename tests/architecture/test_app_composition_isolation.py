"""Only tests/helpers/app_composition.py composes the real app for a test.

A test that calls configure_application itself reads, and on a new computer
writes, the hardware identity file in the machine's real ProgramData folder.
"""

import ast
import unittest

from tests.paths import TESTS_ROOT

COMPOSITION = "configure_application"
HELPER = "helpers/app_composition.py"


def composition_uses(source, label="<source>"):
    """file:line of each place that names the app's composition function."""

    found = set()
    for node in ast.walk(ast.parse(source)):
        if (
            (
                isinstance(node, ast.ImportFrom)
                and any(alias.name == COMPOSITION for alias in node.names)
            )
            or (isinstance(node, ast.Attribute) and node.attr == COMPOSITION)
            or (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and any(
                    isinstance(argument, ast.Constant) and argument.value == COMPOSITION
                    for argument in node.args
                )
            )
        ):
            found.add(f"{label}:{node.lineno}")
    return sorted(found)


class AppCompositionIsolationTests(unittest.TestCase):
    def test_each_way_to_reach_the_composition_is_found(self):
        for source, found in (
            ("from ost_visualizer.config.di_config import configure_application\n", 1),
            ("from x.di_config import configure_application as build\n", 1),
            ("from .di_config import other, configure_application\n", 1),
            ("import x.di_config as c\nc.configure_application()\n", 1),
            ('import_module("x.di_config").configure_application(log_dir=1)\n', 1),
            ('getattr(module, "configure_application")()\n', 1),
            ("from x.di_config import read_startup_theme_choice\n", 0),
            ("from x.theme import configure_application_style\n", 0),
            ('patch.object(main, "configure_application", return_value=1)\n', 0),
        ):
            with self.subTest(source=source):
                self.assertEqual(len(composition_uses(source)), found)

    def test_only_the_isolating_helper_composes_the_real_app(self):
        users = {}
        for path in sorted(TESTS_ROOT.rglob("*.py")):
            label = path.relative_to(TESTS_ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            found = COMPOSITION in source and composition_uses(source, label)
            if found:
                users[label] = found
        self.assertIn(HELPER, users)
        del users[HELPER]
        self.assertEqual(users, {})


if __name__ == "__main__":
    unittest.main()
