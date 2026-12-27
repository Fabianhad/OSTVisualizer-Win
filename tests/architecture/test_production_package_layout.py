import contextlib
import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers.check_script import script_exit_code, write_files
from tests.paths import REPO_ROOT

_SPEC = importlib.util.spec_from_file_location(
    "check_architecture_for_package_layout_tests",
    REPO_ROOT / "tools" / "check_architecture.py",
)
check_architecture = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_architecture)
_FORBIDDEN_IMPORT = "from ..infrastructure.b import x\n"
_LOGGER = 'logging.getLogger("a")'


class ProductionPackageLayoutTests(unittest.TestCase):
    def setUp(self):
        check_architecture.violations.clear()
        self.addCleanup(check_architecture.violations.clear)

    def test_an_init_file_in_a_production_package_is_a_violation(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            package = repo / "ost_visualizer" / "mcp_takeoff"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "proxy.py").write_text("", encoding="utf-8")
            with (
                mock.patch.object(check_architecture, "REPO_ROOT", repo),
                mock.patch.object(
                    check_architecture, "OST_ROOT", repo / "ost_visualizer"
                ),
            ):
                check_architecture.check_package_layout()
                found = [
                    (
                        violation.category,
                        check_architecture.relpath(violation.filepath),
                    )
                    for violation in check_architecture.violations
                ]
        self.assertEqual(
            found, [("package layout", "ost_visualizer/mcp_takeoff/__init__.py")]
        )

    def test_the_production_tree_is_namespace_packages_only(self):
        check_architecture.check_package_layout()
        self.assertEqual(
            [str(violation) for violation in check_architecture.violations], []
        )
        self.assertEqual(list((REPO_ROOT / "ost_visualizer").rglob("__init__.py")), [])

    def test_the_full_scan_reports_the_package_layout_category(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = check_architecture.main()
        self.assertEqual(status, 0, output.getvalue())
        self.assertIn("Package layout: PASS", output.getvalue())


class CheckerRuleTests(unittest.TestCase):
    """Every rule of the checker reports one planted file of a small tree."""

    def setUp(self):
        check_architecture.violations.clear()
        self.addCleanup(check_architecture.violations.clear)

    def scan(self, files):
        check_architecture.violations.clear()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            for relative, source in files.items():
                path = repo / "ost_visualizer" / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(
                    source if isinstance(source, bytes) else source.encode("utf-8")
                )
            with (
                mock.patch.object(check_architecture, "REPO_ROOT", repo),
                mock.patch.object(
                    check_architecture, "OST_ROOT", repo / "ost_visualizer"
                ),
                mock.patch.object(check_architecture, "CMAKE_LISTS", repo / "absent"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                status = check_architecture.main()
                found = [
                    (
                        violation.category,
                        check_architecture.relpath(violation.filepath).removeprefix(
                            "ost_visualizer/"
                        ),
                        violation.line,
                    )
                    for violation in check_architecture.violations
                ]
        self.assertEqual(status, 1 if found else 0)
        return found

    def assertEachReportedOnce(self, category, cases):
        for relative, source, line in cases:
            with self.subTest(file=relative, source=source):
                self.assertEqual(
                    self.scan({relative: source}), [(category, relative, line)]
                )

    def test_an_import_across_a_forbidden_layer_border_is_reported(self):
        self.assertEachReportedOnce(
            "layer",
            (
                ("application/use_cases/a.py", "from ...presentation import x\n", 1),
                (
                    "application/a.py",
                    "import re\nfrom ..infrastructure.b import x\n",
                    2,
                ),
                ("infrastructure/a.py", "from ..presentation.texts import X\n", 1),
                ("infrastructure/a.py", "from ..application.services.b import x\n", 1),
                ("presentation/a.py", "from ..infrastructure.b import x\n", 1),
                ("presentation/a/b.py", "from ...application.services.c import x\n", 1),
                ("domain/a.py", "from ost_visualizer.application.dtos.b import x\n", 1),
                ("domain/a.py", "import ost_visualizer.presentation.texts\n", 1),
                (
                    "infrastructure/a.py",
                    "from ..presentation.visualization.pdf import x\n",
                    1,
                ),
                (
                    "infrastructure/providers.py",
                    "from ..application.services.other_service import x\n",
                    1,
                ),
                (
                    "presentation/dialogs/about_dialog.py",
                    "from ...application.services.other_service import x\n",
                    1,
                ),
            ),
        )

    def test_a_layer_named_after_the_import_word_is_reported(self):
        self.assertEachReportedOnce(
            "layer",
            (
                ("presentation/a/b.py", "from ...application import services\n", 1),
                ("presentation/a.py", "from ost_visualizer import infrastructure\n", 1),
                ("domain/services/a.py", "from ... import application\n", 1),
                (
                    "infrastructure/a.py",
                    "from ..application import dtos, services\n",
                    1,
                ),
                (
                    "infrastructure/a.py",
                    "from ..application import (\n    dtos,\n    services,\n)\n",
                    1,
                ),
            ),
        )

    def test_a_lazy_import_across_a_layer_border_is_reported(self):
        self.assertEachReportedOnce(
            "layer",
            (
                (
                    "domain/a.py",
                    (
                        "import importlib\n\n\ndef load():\n"
                        "    return importlib.import_module(\n"
                        '        "ost_visualizer.infrastructure.sql.writer"\n'
                        "    )\n"
                    ),
                    5,
                ),
                (
                    "domain/a.py",
                    (
                        "from importlib import import_module\n"
                        'import_module("..application.dtos.b", __package__)\n'
                    ),
                    2,
                ),
                (
                    "domain/a.py",
                    '__import__("ost_visualizer.infrastructure.sql.writer")\n',
                    1,
                ),
                (
                    "infrastructure/pdf_metadata_provider.py",
                    'import importlib\nimportlib.import_module("ost_visualizer.presentation.texts")\n',
                    2,
                ),
            ),
        )

    def test_the_allowed_imports_are_not_reported(self):
        self.assertEqual(
            self.scan(
                {
                    "config/di_config.py": "from ..infrastructure.b import x\n",
                    "application/services/a.py": (
                        "from . import b\n"
                        "from ..dtos.c import C\n"
                        "from ...domain import entities\n"
                    ),
                    "infrastructure/a.py": (
                        "from ..application import dtos, events, interfaces\n"
                        "from ..application.interfaces.b import B\n"
                    ),
                    "infrastructure/presentation/a.py": "from ..application import x\n",
                    "infrastructure/pdf_metadata_provider.py": (
                        "import importlib\n"
                        "importlib.import_module(\n"
                        '    "ost_visualizer.presentation.visualization.pdf.ost_pdf"\n'
                        ")\n"
                        'importlib.import_module("win32api")\n'
                    ),
                    "presentation/a.py": (
                        '"""\nfrom ..infrastructure.b import x\n"""\n'
                        "from ..application.dtos.b import B\n"
                        "from ..domain.entities.c import C\n"
                    ),
                    "infrastructure/providers.py": (
                        "from ..application.services.page_load_strategy_service "
                        "import X\n"
                    ),
                    "presentation/dialogs/about_dialog.py": (
                        "from ...application.services.update_check_service import X\n"
                    ),
                }
            ),
            [],
        )

    def test_a_file_with_a_byte_order_mark_is_checked_like_any_other(self):
        for category, relative, source in (
            ("layer", "domain/a.py", "from ..infrastructure.b import x\n"),
            (
                "lifecycle",
                "domain/a.py",
                "class A(IShutdownAware):\n    def cleanup(self): ...\n",
            ),
            ("interface", "domain/a.py", "class Reader(Protocol): ...\n"),
            ("logging", "domain/a.py", "def f(): logging.getLogger(1)\n"),
            ("reflection", "domain/a.py", 'getattr(a, "b")\n'),
            ("shared module", "shared/a.py", "from ..domain import b\n"),
        ):
            with self.subTest(category=category):
                marked = source.encode("utf-8-sig")
                self.assertEqual(
                    self.scan({relative: marked}), [(category, relative, 1)]
                )

    def test_a_file_python_cannot_read_is_reported(self):
        self.assertEachReportedOnce(
            "source file",
            (
                ("domain/a.py", "x = 1\ndef (\n", 2),
                ("shared/a.py", "x = 1\ndef (\n", 2),
                ("mcp_server/a.py", "def (\n", 1),
                ("domain/a.py", b"x = '\xe9'\n", 1),
            ),
        )
        for source in (b"x = 1\0\n", b"# coding: unknown\n"):
            with self.subTest(source=source):
                self.assertEqual(
                    self.scan({"domain/a.py": source}),
                    [("source file", "domain/a.py", 1)],
                )
        with mock.patch.object(
            check_architecture, "_parsed", side_effect=PermissionError("in use")
        ):
            self.assertEqual(
                self.scan({"domain/a.py": ""}), [("source file", "domain/a.py", 1)]
            )

    def test_a_broken_file_does_not_hide_the_findings_of_the_others(self):
        self.assertEqual(
            self.scan(
                {
                    "domain/a.py": "def (\n",
                    "domain/b.py": 'getattr(a, "b")\n',
                }
            ),
            [("source file", "domain/a.py", 1), ("reflection", "domain/b.py", 1)],
        )

    def test_the_package_rules_are_part_of_the_full_scan(self):
        self.assertEachReportedOnce("package layout", (("domain/__init__.py", "", 1),))
        self.assertEachReportedOnce(
            "shared module", (("shared/a.py", "from ..domain import b\n", 1),)
        )

    def test_a_publish_in_a_thread_hosting_file_is_reported(self):
        self.assertEachReportedOnce(
            "eventbus",
            (
                (
                    "infrastructure/transaction_monitor.py",
                    "def run(self):\n    self._event_bus.publish(1)\n",
                    2,
                ),
            ),
        )
        self.assertEqual(
            self.scan({"infrastructure/other.py": "event_bus.publish(1)\n"}), []
        )

    def test_a_class_with_two_ways_to_end_is_reported(self):
        body = "    def cleanup(self):\n        return 1\n"
        self.assertEachReportedOnce(
            "lifecycle", (("domain/a.py", f"class A(IShutdownAware):\n{body}", 1),)
        )
        self.assertEqual(self.scan({"domain/a.py": f"class A:\n{body}"}), [])

    def test_an_interface_name_outside_the_rules_is_reported(self):
        self.assertEachReportedOnce(
            "interface",
            (
                ("domain/a.py", "class Reader(Protocol):\n    x: int\n", 1),
                (
                    "domain/a.py",
                    "import abc\n\n\nclass IReader(abc.ABC):\n    x = 1\n",
                    4,
                ),
            ),
        )
        self.assertEqual(
            self.scan(
                {
                    "domain/a.py": (
                        "class IReader(Protocol):\n    x: int\n\n\n"
                        "class BaseExporter(ABC):\n    x = 1\n"
                    )
                }
            ),
            [],
        )

    def test_a_logger_made_inside_a_function_is_reported(self):
        self.assertEachReportedOnce(
            "logging",
            (("domain/a.py", 'def f():\n    return logging.getLogger("a")\n', 2),),
        )
        self.assertEqual(
            self.scan(
                {
                    "domain/a.py": (
                        "logger = logging.getLogger(__name__)\n\n\n"
                        "class A:\n    def __init__(self):\n"
                        "        self.logger = logging.getLogger(__name__)\n"
                    )
                }
            ),
            [],
        )

    def test_a_native_module_outside_its_folder_is_reported(self):
        name = "ost_snap.cp311-win_amd64.pyd"
        home = "presentation/components/plan_view/components"
        self.assertEqual(self.scan({f"{home}/{name}": ""}), [])
        self.assertEqual(
            self.scan({f"domain/{name}": ""}), [("cpp", "domain/ost_snap.pyd", 0)]
        )
        self.assertEqual(
            self.scan({f"{home}/{name}": "", f"domain/{name}": ""}),
            [("cpp", "?", 0), ("cpp", "domain/ost_snap.pyd", 0)],
        )

    def test_a_native_module_imported_from_another_layer_is_reported(self):
        self.assertEachReportedOnce(
            "cpp", (("application/a.py", "import re\nimport ost_pdf\n", 2),)
        )
        self.assertEqual(
            self.scan({"presentation/a.py": "from .pdf import ost_pdf\n"}), []
        )

    def test_a_call_that_reads_or_writes_an_attribute_by_name_is_reported(self):
        self.assertEachReportedOnce(
            "reflection",
            (
                ("domain/a.py", 'getattr(a, "b")\n', 1),
                ("domain/a.py", 'x = 1\nhasattr(a, "b")\n', 2),
                ("domain/a.py", 'setattr(a, "b", 1)\n', 1),
                ("domain/a.py", 'builtins.getattr(a, "b")\n', 1),
            ),
        )

    def test_a_file_a_rule_leaves_out_does_not_end_the_scan(self):
        for files, found in (
            (
                {"config/a.py": _FORBIDDEN_IMPORT, "domain/a.py": _FORBIDDEN_IMPORT},
                ("layer", "domain/a.py", 1),
            ),
            (
                {"main.py": "", "domain/a.py": _FORBIDDEN_IMPORT},
                ("layer", "domain/a.py", 1),
            ),
            (
                {"main.py": "", "application/a.py": "import ost_pdf\n"},
                ("cpp", "application/a.py", 1),
            ),
            (
                {
                    "application/logger_factory.py": "",
                    "domain/a.py": f"def f(): {_LOGGER}\n",
                },
                ("logging", "domain/a.py", 1),
            ),
            (
                {
                    "infrastructure/a.py": "",
                    "infrastructure/transaction_monitor.py": "event_bus.publish(1)\n",
                },
                ("eventbus", "infrastructure/transaction_monitor.py", 1),
            ),
        ):
            with self.subTest(files=sorted(files)):
                self.assertEqual(self.scan(files), [found])

    def test_only_the_about_dialog_reads_the_update_check_service(self):
        source = "from ...application.services.update_check_service import X\n"
        self.assertEqual(
            self.scan({"presentation/dialogs/about_dialog.py": source}), []
        )
        path = "presentation/utils/window_configurator.py"
        self.assertEachReportedOnce("layer", ((path, source, 1),))

    def test_the_thread_hosting_files_are_known(self):
        self.assertEqual(
            check_architecture.THREAD_TARGET_FILES,
            {
                "license_validation_scheduler.py",
                "pdf_rendering_service.py",
                "transaction_monitor.py",
            },
        )

    def test_every_line_after_the_constructor_is_read_for_loggers(self):
        head = "class A:\n    def __init__(self):\n        pass\n\n    def f(self):\n"
        self.assertEachReportedOnce(
            "logging",
            (
                ("domain/a.py", f"{head}        {_LOGGER}\n        return 1\n", 6),
                (
                    "domain/a.py",
                    f"{head}        if self:\n            {_LOGGER}\n",
                    7,
                ),
            ),
        )

    def test_the_changed_only_scan_reads_exactly_the_changed_files(self):
        def changed():
            return {(check_architecture.OST_ROOT / "domain" / "a.py").resolve()}

        with (
            mock.patch.object(check_architecture, "CHANGED_ONLY", True),
            mock.patch.object(check_architecture, "_changed_py_files_once", changed),
        ):
            self.assertEqual(
                self.scan(
                    {"domain/a.py": _FORBIDDEN_IMPORT, "domain/b.py": _FORBIDDEN_IMPORT}
                ),
                [("layer", "domain/a.py", 1)],
            )

    def test_the_changed_files_are_the_staged_and_the_modified_python_files(self):
        asked = []

        def run(command, **options):
            asked.append((command, options["cwd"]))
            staged = "--cached" in command
            names = "domain/a.py\nnote.md\n" if staged else "domain/b.py\n"
            return subprocess.CompletedProcess(command, 0, stdout=names)

        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(check_architecture, "REPO_ROOT", Path(directory)),
            mock.patch.object(check_architecture.subprocess, "run", run),
        ):
            repo = Path(directory)
            self.assertEqual(
                check_architecture._get_changed_py_files(),
                {(repo / name).resolve() for name in ("domain/a.py", "domain/b.py")},
            )
        names = ["--name-only", "--diff-filter=ACMR"]
        self.assertEqual(
            asked,
            [
                (["git", "diff", "--cached", *names], repo),
                (["git", "diff", *names], repo),
            ],
        )

    def test_the_output_names_each_finding(self):
        output = io.StringIO()
        with mock.patch.object(
            check_architecture, "echo", lambda text="": output.write(f"{text}\n")
        ):
            self.scan({"domain/a.py": _FORBIDDEN_IMPORT})
        self.assertIn(
            "[layer] ost_visualizer/domain/a.py:1: domain must not import "
            "infrastructure",
            output.getvalue(),
        )
        self.assertIn("Layer boundaries: FAIL (1)", output.getvalue())

    def test_a_finding_ends_the_script_with_a_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            write_files(repo, {"ost_visualizer/domain/a.py": _FORBIDDEN_IMPORT})
            self.assertEqual(script_exit_code(repo, "check_architecture"), 1)


if __name__ == "__main__":
    unittest.main()
