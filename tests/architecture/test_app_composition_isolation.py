"""Only tests/helpers/app_composition.py composes the real app for a test.

A test that calls configure_application itself reads, and on a new computer
writes, the hardware identity file in the machine's real ProgramData folder.

The same file is reached around the composition: by main(), by an HWIDGenerator
made without an identity path or repository, and by the hwid provider of
RepositoryProvider. A test may use one of them only in a function that replaces
what leads to the real file with patch or patch.object.
"""

import ast
import unittest

from tests.paths import TESTS_ROOT

COMPOSITION = "configure_application"
HELPER = "helpers/app_composition.py"
MAIN_MODULE = "ost_visualizer.main"
GENERATOR = "HWIDGenerator"
PROVIDER = "get_hwid_provider"
IDENTITY_FOLDER = "get_machine_app_data_dir"
IDENTITY_ARGUMENTS = ("identity_path", "identity_repository")
PATCHERS = frozenset({"patch", "object"})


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


def _imported_names(tree):
    """Local name -> full dotted name of every import of the module."""

    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update({a.asname: a.name for a in node.names if a.asname})
        elif isinstance(node, ast.ImportFrom):
            names.update(
                {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
            )
    return names


def _full_name(node, imported):
    """Dotted name of what an expression names; import_module counts as an import."""

    if isinstance(node, ast.Name):
        return imported.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return f"{_full_name(node.value, imported)}.{node.attr}"
    if (
        isinstance(node, ast.Call)
        and _full_name(node.func, imported).split(".")[-1] == "import_module"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    ):
        return str(node.args[0].value)
    return ""


def _function_of(tree):
    """Each node -> the innermost function it stands in, or the module."""

    functions = {}
    pending = [(tree, tree)]
    while pending:
        node, function = pending.pop()
        for child in ast.iter_child_nodes(node):
            functions[child] = function
            inside = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            pending.append((child, child if inside else function))
    return functions


def _replaced_names(tree, functions):
    """Function -> the last part of each name it replaces with patch."""

    replaced = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func).split(".")[-1] in PATCHERS
        ):
            names = replaced.setdefault(functions[node], set())
            names.update(
                argument.value.split(".")[-1]
                for argument in node.args[:2]
                if isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
            )
    return replaced


def _is_none(node):
    return isinstance(node, ast.Constant) and node.value is None


def _uses_the_default_identity(call):
    given = list(call.args[:1]) + [
        keyword.value for keyword in call.keywords if keyword.arg in IDENTITY_ARGUMENTS
    ]
    return all(_is_none(argument) for argument in given)


def _needed_replacements(node, imported):
    """Names of which one must be replaced where node stands, or nothing."""

    if (
        isinstance(node, (ast.Name, ast.Attribute))
        and _full_name(node, imported) == f"{MAIN_MODULE}.main"
    ):
        return {COMPOSITION}
    if isinstance(node, ast.Attribute) and node.attr == PROVIDER:
        return {GENERATOR, IDENTITY_FOLDER}
    if (
        isinstance(node, ast.Call)
        and _full_name(node.func, imported).split(".")[-1] == GENERATOR
        and _uses_the_default_identity(node)
    ):
        return {IDENTITY_FOLDER}
    return set()


def identity_uses(source, label="<source>"):
    """file:line of each place that reaches the real identity file unreplaced."""

    tree = ast.parse(source)
    imported = _imported_names(tree)
    functions = _function_of(tree)
    replaced = _replaced_names(tree, functions)
    return sorted(
        {
            f"{label}:{node.lineno}"
            for node in ast.walk(tree)
            for needed in [_needed_replacements(node, imported)]
            if needed and not needed & replaced.get(functions[node], set())
        }
    )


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

    def test_each_way_around_the_composition_is_found(self):
        for source, found in (
            ("from ost_visualizer import main\nmain.main()\n", 1),
            ("from ost_visualizer import main as app\napp.main()\n", 1),
            ("from ost_visualizer.main import main\nmain()\n", 1),
            ("from ost_visualizer.main import main as run\nThread(target=run)\n", 1),
            ("import ost_visualizer.main\nost_visualizer.main.main()\n", 1),
            ("import ost_visualizer.main as m\nm.main()\n", 1),
            ('import_module("ost_visualizer.main").main()\n', 1),
            ("RepositoryProvider(log).get_hwid_provider()()\n", 1),
            ("read = provider.get_hwid_provider\n", 1),
            ("HWIDGenerator().get_hwid()\n", 1),
            ("hwid_generator.HWIDGenerator(logger=log)\n", 1),
            ("HWIDGenerator(identity_path=None)\n", 1),
            ("HWIDGenerator(None, reader)\n", 1),
            ("from x import HWIDGenerator as G\nG()\n", 1),
            ("HWIDGenerator(path).get_hwid()\n", 0),
            ("HWIDGenerator(identity_path=path).get_hwid()\n", 0),
            ("HWIDGenerator(identity_repository=saved).get_hwid()\n", 0),
            ("from ost_visualizer.mcp_server import main\nmain.main()\n", 0),
            ("from ost_visualizer.main import _socket_payload\n", 0),
            ("unittest.main()\nmain()\nmain.main()\n", 0),
            ("SimpleNamespace(get_hwid_provider=lambda: read)\n", 0),
        ):
            with self.subTest(source=source):
                self.assertEqual(len(identity_uses(source)), found)

    def test_only_a_replacement_in_the_same_function_makes_a_use_safe(self):
        head = "from ost_visualizer import main as app\n"
        run = "app.main()"
        read = "HWIDGenerator().get_hwid()"
        provide = "provider.get_hwid_provider()"
        composition = 'patch.object(app, "configure_application")'
        folder = 'patch("x.hwid_generator.get_machine_app_data_dir")'
        generator = 'patch.object(providers, "HWIDGenerator")'
        for replacement, use, found in (
            (composition, run, 0),
            ('mock.patch("ost_visualizer.main.configure_application")', run, 0),
            ('patch.object(app, "SplashScreen")', run, 1),
            ('print("configure_application")', run, 1),
            (folder, run, 1),
            (folder, read, 0),
            (composition, read, 1),
            (generator, provide, 0),
            (folder, provide, 0),
            (composition, provide, 1),
        ):
            with self.subTest(replacement=replacement, use=use):
                source = f"{head}def f():\n    with {replacement}:\n        {use}\n"
                self.assertEqual(len(identity_uses(source)), found)
        for source in (
            f"{head}def f():\n    {composition}\ndef g():\n    {run}\n",
            f"{head}{composition}\nasync def g():\n    {run}\n",
            f"{head}def f():\n    def g():\n        {composition}\n    {run}\n",
        ):
            with self.subTest(source=source):
                self.assertEqual(len(identity_uses(source)), 1)
        decorated = f"{head}@{composition}\ndef f(built):\n    {run}\n"
        self.assertEqual(identity_uses(decorated), [])

    def test_no_test_reaches_the_real_identity_file(self):
        found = [
            use
            for path in sorted(TESTS_ROOT.rglob("*.py"))
            for use in identity_uses(
                path.read_text(encoding="utf-8"),
                path.relative_to(TESTS_ROOT).as_posix(),
            )
        ]
        self.assertEqual(found, [])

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
