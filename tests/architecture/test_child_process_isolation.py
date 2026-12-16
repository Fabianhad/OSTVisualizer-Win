"""Every child process a test starts gets an isolated environment.

A child that inherits os.environ sees the developer's real profile, where the
app keeps its settings, license cache, log and AI token. Every subprocess call
in the tests passes env=isolated_child_environment(...) from
tests/helpers/child_environment.py, directly or through a variable assigned
from it in the same function.
"""

import ast
import re
import unittest

from tests.paths import TESTS_ROOT

HELPER = "isolated_child_environment"
SPAWN_FUNCTIONS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
FORBIDDEN_CALLS = frozenset(
    {
        ("os", "system"),
        ("os", "popen"),
        ("asyncio", "create_subprocess_exec"),
        ("asyncio", "create_subprocess_shell"),
    }
)
FORBIDDEN_PREFIXES = (("os", "exec"), ("os", "spawn"))
# Worker pools inherit os.environ and take no env; each use is listed with the
# reason it cannot reach the real profile.
WORKER_POOL_FILES = {
    "helpers/sql/two_client_support.py": (
        "the SQL clients get an explicit ClientProcessConfiguration and reach "
        "only the disposable SQL database (live SQL tests are gated)"
    ),
    "infrastructure/hardware/test_hwid_generator.py": (
        "the workers get an explicit temporary identity file path"
    ),
}
_WORKER_POOL_NAMES = frozenset({"multiprocessing", "ProcessPoolExecutor"})


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_helper_call(node):
    return isinstance(node, ast.Call) and _name(node.func) == HELPER


def _scope_of(node, parents):
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            return node
    return node


def _assigned_from_helper(name, scope):
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and _is_helper_call(node.value):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and _is_helper_call(node.value):
            targets = [node.target]
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return True
    return False


def _isolated(env, call, parents):
    if env is None:
        return False
    if _is_helper_call(env):
        return True
    return isinstance(env, ast.Name) and _assigned_from_helper(
        env.id, _scope_of(call, parents)
    )


def violations_in(source, label="<source>"):
    """file:line findings for one module's source."""

    tree = ast.parse(source)
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "QProcess":
            found.append((node.lineno, f"{label}:{node.lineno}: QProcess"))
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        owner = _name(node.func.value)
        function = node.func.attr
        if (owner, function) in FORBIDDEN_CALLS or any(
            owner == module and function.startswith(prefix)
            for module, prefix in FORBIDDEN_PREFIXES
        ):
            found.append((node.lineno, f"{label}:{node.lineno}: {owner}.{function}"))
        elif owner == "subprocess" and function in SPAWN_FUNCTIONS:
            env = next((k.value for k in node.keywords if k.arg == "env"), None)
            if not _isolated(env, node, parents):
                message = f"subprocess.{function} without env={HELPER}(...)"
                found.append((node.lineno, f"{label}:{node.lineno}: {message}"))
    return [finding for _line, finding in sorted(found)]


def uses_worker_pool(source):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            alias.name.split(".")[0] in _WORKER_POOL_NAMES for alias in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom) and (
            (node.module or "").split(".")[0] in _WORKER_POOL_NAMES
            or any(alias.name in _WORKER_POOL_NAMES for alias in node.names)
        ):
            return True
    return False


# Only a module that names one of these can start a process.
_SPAWN_MARKERS = (
    "subprocess",
    "QProcess",
    "os.system",
    "os.popen",
    "os.exec",
    "os.spawn",
    "create_subprocess",
    "multiprocessing",
    "ProcessPoolExecutor",
)


def iter_test_sources():
    for path in sorted(TESTS_ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if any(marker in source for marker in _SPAWN_MARKERS):
            yield path.relative_to(TESTS_ROOT).as_posix(), source


class ChildProcessIsolationTests(unittest.TestCase):
    def test_the_check_tells_isolated_children_from_inheriting_ones(self):
        source = """
import os, subprocess
from tests.helpers.child_environment import isolated_child_environment

def isolated(self):
    subprocess.run(["x"], env=isolated_child_environment(self))
    environment = isolated_child_environment(self, QT_QPA_PLATFORM="offscreen")
    subprocess.Popen(["x"], env=environment)

def inheriting(self):
    subprocess.run(["x"])
    subprocess.check_output(["x"], env=os.environ.copy())
    environment = dict(os.environ, X="1")
    subprocess.call(["x"], env=environment)
    os.system("x")
    os.execv("x", [])
    other = isolated_child_environment(self)
    QProcess().start("x")

def borrowed(self):
    subprocess.run(["x"], env=environment)
"""
        self.assertEqual(
            violations_in(source),
            [
                f"<source>:11: subprocess.run without env={HELPER}(...)",
                f"<source>:12: subprocess.check_output without env={HELPER}(...)",
                f"<source>:14: subprocess.call without env={HELPER}(...)",
                "<source>:15: os.system",
                "<source>:16: os.execv",
                "<source>:18: QProcess",
                f"<source>:21: subprocess.run without env={HELPER}(...)",
            ],
        )

    def test_every_child_process_of_the_tests_gets_the_isolated_environment(self):
        found = [
            finding
            for label, source in iter_test_sources()
            for finding in violations_in(source, label)
        ]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_scan_reads_every_module_that_names_subprocess(self):
        scanned = {label for label, _source in iter_test_sources()}
        naming = {
            path.relative_to(TESTS_ROOT).as_posix()
            for path in TESTS_ROOT.rglob("*.py")
            if re.search(r"\bsubprocess\b", path.read_text(encoding="utf-8"))
        }
        self.assertIn("helpers/test_child_environment.py", naming)
        self.assertLessEqual(naming, scanned)

    def test_worker_pools_are_only_in_the_assessed_files(self):
        users = {
            label for label, source in iter_test_sources() if uses_worker_pool(source)
        }
        self.assertEqual(users, set(WORKER_POOL_FILES))


if __name__ == "__main__":
    unittest.main()
