import json
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import inventory_test_layout as layout

_FILES = {
    "ost_visualizer/pkg/__init__.py": "",
    "ost_visualizer/pkg/covered.py": """
        class Lease:
            def close_owner(self):
                try:
                    return 1
                except ValueError:
                    raise
            def _helper(self):
                return 2
        """,
    "ost_visualizer/pkg/interfaces/i_port.py": """
        class IPort:
            def read(self):
                ...
        """,
    "ost_visualizer/pkg/constants.py": "LIMIT = 3\n",
    "ost_visualizer/pkg/data.py": """
        class Record:
            def describe(self):
                \"\"\"Docstring only.\"\"\"
            def empty(self):
                pass
        """,
    "ost_visualizer/pkg/integrated.py": "def run():\n    x = 1\n    return x\n",
    "ost_visualizer/pkg/neighbor.py": "def helper():\n    x = 1\n    return x\n",
    "ost_visualizer/pkg/observed.py": "def seen():\n    x = 1\n    return x\n",
    "ost_visualizer/pkg/thin.py": """
        class Wrapper:
            def __init__(self):
                self.inner = object()
            def forward(self):
                return self.inner.forward()
        """,
    "tools/reviewed.py": "def operate():\n    x = 1\n    return x\n",
    "tools/plain.py": "def work():\n    x = 1\n    return x\n",
    "sql_server/python/ostv_sql_admin/thing.py": "def act():\n    x = 1\n    return x\n",
    "tests/pkg/test_covered.py": """
        import ost_visualizer.pkg.covered as covered_module
        from ost_visualizer.pkg.covered import Lease
        from ost_visualizer.pkg.neighbor import helper
        from ostv_sql_admin.thing import act
        from unrelated import thing

        class LeaseTests:
            def test_lease(self):
                Lease().close_owner()
                helper()
                act()

            def support(self):
                return covered_module

        class EmptyTests:
            def helper(self):
                return thing

        def test_free():
            Lease()

        def not_a_test():
            return Lease
        """,
    "tests/integration/test_flow.py": """
        from ost_visualizer.pkg.data import Record
        from ost_visualizer.pkg.integrated import run

        def test_flow():
            run()
            run()
        """,
}
_EXECUTION = {
    "successful": True,
    "suite": "focused",
    "observed_functions": {"ost_visualizer/pkg/observed.py": ["seen"]},
}
_EXTRA_SOURCES = (
    "tools/reviewed.py\ntools/plain.py\nsql_server/python/ostv_sql_admin/thing.py\n"
)


def _build_repository(root, execution):
    for relative, text in _FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    if execution is not None:
        (root / "tests" / "execution_inventory.json").write_text(
            json.dumps(execution), encoding="utf-8"
        )


def _inventory(execution=_EXECUTION):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        _build_repository(root, execution)
        with (
            patch.object(layout, "ROOT", root),
            patch.object(layout, "git_executable", return_value="git"),
            patch.object(
                layout.subprocess, "check_output", return_value=_EXTRA_SOURCES
            ) as check_output,
            patch.dict(
                layout.REVIEWED_COVERAGE_NOTES, {"tools/reviewed.py": "Reviewed."}
            ),
        ):
            result = layout.inventory()
        check_output.assert_called_once_with(
            ["git", "ls-files", "*.py", ":!:tests/*", ":!:ost_visualizer/*"],
            cwd=root,
            text=True,
        )
    return result


class InventoryLayoutTests(unittest.TestCase):
    def test_every_coverage_classification_follows_the_documented_precedence(self):
        result = _inventory()
        self.assertEqual(
            {
                source: entry["coverage_classification"]
                for source, entry in result["source_to_tests"].items()
            },
            {
                "ost_visualizer/pkg/__init__.py": (
                    "package exports; no separate test shell"
                ),
                "ost_visualizer/pkg/constants.py": (
                    "constants/entry point; no independent function tests"
                ),
                "ost_visualizer/pkg/covered.py": "primary test module",
                "ost_visualizer/pkg/data.py": (
                    "declaration/data contract; tested through consuming behavior"
                ),
                "ost_visualizer/pkg/integrated.py": (
                    "integration references; no dedicated direct unit tests"
                ),
                "ost_visualizer/pkg/interfaces/i_port.py": (
                    "declaration contract; implementations and architecture "
                    "checks own behavior"
                ),
                "ost_visualizer/pkg/neighbor.py": (
                    "referenced by neighboring tests; no dedicated direct unit tests"
                ),
                "ost_visualizer/pkg/observed.py": (
                    "executed through broader suite; no isolated primary"
                ),
                "ost_visualizer/pkg/thin.py": (
                    "thin delegation; no direct wrapper tests (writer/service "
                    "boundaries have primary tests)"
                ),
                "sql_server/python/ostv_sql_admin/thing.py": (
                    "referenced by neighboring tests; no dedicated direct unit tests"
                ),
                "tools/plain.py": (
                    "no explicit direct test import; indirect coverage not inferred"
                ),
                "tools/reviewed.py": (
                    "reviewed adapter/operational entry point; see review note"
                ),
            },
        )

    def test_source_entries_list_symbols_tests_and_observations_in_order(self):
        result = _inventory()
        self.assertEqual(
            result["source_to_tests"]["ost_visualizer/pkg/covered.py"],
            {
                "primary_test": "tests/pkg/test_covered.py",
                "primary_exists": True,
                "symbols": ["Lease", "Lease.close_owner", "Lease._helper"],
                "public_symbols": ["Lease", "Lease.close_owner"],
                "private_helpers": ["Lease._helper"],
                "failure_path_symbols": ["close_owner"],
                "ownership_lifecycle_symbols": [
                    "Lease",
                    "Lease.close_owner",
                    "Lease._helper",
                ],
                "behavior_kind": "implemented behavior",
                "import_reference_tests": ["tests/pkg/test_covered.py"],
                "integration_reference_tests": [],
                "review_note": "",
                "observed_function_calls": [],
                "symbols_without_observed_call": [
                    "Lease",
                    "Lease.close_owner",
                    "Lease._helper",
                ],
                "coverage_classification": "primary test module",
            },
        )
        observed = result["source_to_tests"]["ost_visualizer/pkg/observed.py"]
        self.assertEqual(observed["observed_function_calls"], ["seen"])
        self.assertEqual(observed["symbols_without_observed_call"], [])
        self.assertEqual(
            result["source_to_tests"]["tools/plain.py"]["primary_test"],
            "tests/tools/test_plain.py",
        )
        self.assertEqual(
            result["source_to_tests"]["ost_visualizer/pkg/thin.py"]["behavior_kind"],
            "thin delegation",
        )
        self.assertEqual(
            result["source_to_tests"]["ost_visualizer/pkg/integrated.py"][
                "integration_reference_tests"
            ],
            ["tests/integration/test_flow.py"],
        )
        self.assertEqual(
            result["source_to_tests"]["tools/reviewed.py"]["review_note"], "Reviewed."
        )
        self.assertEqual(
            list(result["production"]),
            sorted(result["production"], key=lambda name: name),
        )
        self.assertEqual(result["production"]["ost_visualizer/pkg/constants.py"], [])

    def test_test_modules_record_project_imports_groups_and_calls(self):
        result = _inventory()
        self.assertEqual(
            list(result["tests"]),
            ["tests/integration/test_flow.py", "tests/pkg/test_covered.py"],
        )
        covered = result["tests"]["tests/pkg/test_covered.py"]
        self.assertEqual(
            covered["imports"],
            {
                "covered_module": ("ost_visualizer.pkg.covered", ""),
                "Lease": ("ost_visualizer.pkg.covered", "Lease"),
                "helper": ("ost_visualizer.pkg.neighbor", "helper"),
                "act": ("ostv_sql_admin.thing", "act"),
            },
        )
        self.assertEqual(
            covered["groups"],
            [
                {
                    "name": "LeaseTests",
                    "tests": ["test_lease"],
                    "references": {
                        "ost_visualizer.pkg.covered:Lease": 1,
                        "ost_visualizer.pkg.neighbor:helper": 1,
                        "ostv_sql_admin.thing:act": 1,
                        "ost_visualizer.pkg.covered:": 1,
                    },
                    "calls": ["Lease", "Lease().close_owner", "act", "helper"],
                },
                {
                    "name": "test_free",
                    "tests": ["test_free"],
                    "references": {"ost_visualizer.pkg.covered:Lease": 1},
                    "calls": ["Lease"],
                },
            ],
        )
        self.assertEqual(
            result["tests"]["tests/integration/test_flow.py"]["groups"][0][
                "references"
            ],
            {"ost_visualizer.pkg.integrated:run": 2},
        )

    def test_the_execution_snapshot_drops_observations_and_needs_success(self):
        result = _inventory()
        self.assertEqual(
            result["execution_snapshot"], {"successful": True, "suite": "focused"}
        )
        self.assertTrue(result["analysis_limits"].startswith("Static symbols"))
        failed = _inventory({**_EXECUTION, "successful": False})
        self.assertEqual(
            failed["source_to_tests"]["ost_visualizer/pkg/observed.py"][
                "coverage_classification"
            ],
            "no explicit direct test import; indirect coverage not inferred",
        )
        missing = _inventory(None)
        self.assertEqual(missing["execution_snapshot"], {})
        self.assertEqual(
            missing["source_to_tests"]["ost_visualizer/pkg/observed.py"][
                "observed_function_calls"
            ],
            [],
        )


if __name__ == "__main__":
    unittest.main()
