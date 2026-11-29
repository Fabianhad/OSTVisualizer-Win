import ast
import json
import unittest
from pathlib import Path
from tests.paths import REPO_ROOT

_PACKAGE = REPO_ROOT / "ost_visualizer"
_REGISTRY = _PACKAGE / "presentation" / "managers" / "shortcut_registry.py"
_REGISTRY_MODULES = {
    "shortcut_registry",
    "ost_visualizer.presentation.managers.shortcut_registry",
}
_ALLOWLIST = Path(__file__).with_name("shortcut_key_allowlist.json")


def _is_qt_key_literal(node):
    return (
        isinstance(node, ast.Attribute)
        and node.attr.startswith("Key_")
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "Key"
    )


def _registry_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[-1] == "shortcut_registry":
                names.update(alias.asname or alias.name for alias in node.names)
    return names


_KEY_HANDLERS = {"keyPressEvent", "keyReleaseEvent", "eventFilter", "event"}
_EVENT_NAMES = {"event", "key_event", "e"}


def _is_key_read(node, in_key_handler):
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "key"
        and not node.args
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in _EVENT_NAMES
    ):
        return True
    return in_key_handler and isinstance(node, ast.Name) and node.id == "key"


def _key_handler_nodes(tree):
    inside = set()
    for function in ast.walk(tree):
        if (
            isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            and function.name in _KEY_HANDLERS
        ):
            inside.update(id(node) for node in ast.walk(function))
    return inside


def _operand_names(node):
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        for element in node.elts:
            yield from _operand_names(element)
    elif isinstance(node, ast.Name):
        yield node.id
    elif not _is_qt_key_literal(node):
        yield ast.unparse(node)


def scan(root=_PACKAGE):
    findings = []
    for path in sorted(root.rglob("*.py")):
        if path == _REGISTRY:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        relative = path.relative_to(REPO_ROOT).as_posix()
        declared = _registry_names(tree)
        handler_nodes = _key_handler_nodes(tree)
        for node in ast.walk(tree):
            if _is_qt_key_literal(node):
                findings.append((relative, ast.unparse(node), node.lineno))
            if isinstance(node, ast.Compare):
                in_handler = id(node) in handler_nodes
                operands = [node.left, *node.comparators]
                if not any(_is_key_read(operand, in_handler) for operand in operands):
                    continue
                for operand in operands:
                    if _is_key_read(operand, in_handler):
                        continue
                    for name in _operand_names(operand):
                        if name not in declared:
                            findings.append((relative, name, node.lineno))
    return findings


class ShortcutKeyScanTests(unittest.TestCase):
    def _allowlist(self):
        data = json.loads(_ALLOWLIST.read_text(encoding="utf-8"))
        return data["entries"]

    def test_every_handled_key_is_declared_in_the_shortcut_registry(self):
        allowed = {(entry["file"], entry["key"]) for entry in self._allowlist()}
        missing = [
            f"{path}:{line}: {key}"
            for path, key, line in scan()
            if (path, key) not in allowed
        ]
        self.assertEqual(missing, [])

    def test_every_allowlist_entry_has_a_reason_and_is_still_needed(self):
        found = {(path, key) for path, key, _line in scan()}
        for entry in self._allowlist():
            with self.subTest(entry=entry):
                self.assertTrue(entry["reason"].strip())
                self.assertIn((entry["file"], entry["key"]), found)

    def test_handler_keys_and_registry_declarations_match_both_ways(self):
        from ost_visualizer.presentation.managers import shortcut_registry

        imported = set()
        for path in sorted(_PACKAGE.rglob("*.py")):
            if path == _REGISTRY:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            imported.update(
                name
                for name in _registry_names(tree)
                if name.startswith("KEY_") or name == "NUDGE_KEYS"
            )
        declared = {
            name
            for entry in shortcut_registry.SHORTCUT_ENTRIES
            for name in entry.handler_keys
        }
        self.assertEqual(declared, imported)
        for entry in shortcut_registry.SHORTCUT_ENTRIES:
            if entry.key is None:
                continue
            with self.subTest(entry=entry.entry_id):
                self.assertTrue(entry.handler_keys or entry.action_key)
                for name in entry.handler_keys:
                    self.assertEqual(getattr(shortcut_registry, name), entry.key)

    def test_the_scan_finds_literal_keys_and_undeclared_names(self):
        import tempfile

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            sample = Path(folder) / "ost_visualizer" / "widget.py"
            sample.parent.mkdir()
            sample.write_text(
                "from .managers.shortcut_registry import KEY_CANCEL\n"
                "def keyPressEvent(self, event):\n"
                "    if event.key() == KEY_CANCEL:\n"
                "        return\n"
                "    if event.key() == Qt.Key.Key_F5:\n"
                "        return\n"
                "    if event.key() in {KEY_CANCEL, OTHER_KEY}:\n"
                "        return\n",
                encoding="utf-8",
            )
            import tests.architecture.test_shortcut_key_scan as module

            original = module.REPO_ROOT
            module.REPO_ROOT = Path(folder)
            try:
                found = sorted(scan(Path(folder) / "ost_visualizer"))
            finally:
                module.REPO_ROOT = original
        self.assertEqual(
            found,
            [
                ("ost_visualizer/widget.py", "OTHER_KEY", 7),
                ("ost_visualizer/widget.py", "Qt.Key.Key_F5", 5),
            ],
        )


if __name__ == "__main__":
    unittest.main()
