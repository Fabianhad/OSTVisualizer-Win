import contextlib
import io
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.helpers.check_script import script_exit_code, write_files
from tools import check_dependencies as dependencies

_BUILD_SCRIPT = textwrap.dedent(
    """\
    $CommonNofollowArgs = @(
        "--nofollow-import-to=sqlite3,faulthandler,Nuitka"
    )
    $DesktopTrimArgs = @(
        '--noinclude-qt-plugins=tls'
        '--nofollow-import-to=pywin,win32ui'
        '--noinclude-dlls=PySide6/qt-plugins/platforms/qminimal.dll'
    )
    $mcpNuitkaArgs = @(
        "--nofollow-import-to=PySide6,ost_visualizer.presentation"
    )
    """
)
_MAIN = textwrap.dedent(
    """\
    import faulthandler
    import pyodbc
    from PySide6 import QtCore, QtWidgets
    def lazy():
        import win32api
        from win32com.client import Dispatch
    """
)
_REQUIREMENTS = "pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n"
_UNKNOWN = "'requests' is imported but has no entry in IMPORT_DISTRIBUTIONS"


class RepositoryDependencyTests(unittest.TestCase):
    def test_the_repository_declares_exactly_what_production_imports(self):
        self.assertEqual(dependencies.check(), [])

    def test_the_command_line_check_reports_success(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(dependencies.main([]), 0)
        self.assertIn(
            "Runtime dependencies, PySide6 modules and build exclusions match the imports of production code.",
            output.getvalue(),
        )

    def test_the_scan_reaches_production_code_and_the_desktop_trim(self):
        imports, _, _ = dependencies.collect_imports(dependencies.production_files())
        self.assertIn("PySide6.QtWidgets", imports)
        self.assertIn("win32com.client", imports)
        self.assertIn("ost_visualizer.presentation.visualization.pdf.ost_pdf", imports)
        nofollow, plugins, platforms = dependencies.read_build_arguments(
            [dependencies.REPO_ROOT / path for path in dependencies.BUILD_SCRIPTS]
        )
        self.assertEqual(nofollow["win32ui"], "build.ps1")
        self.assertNotIn("PySide6", nofollow)
        self.assertEqual(plugins, {"tls"})
        self.assertTrue(platforms)

    def test_every_build_only_requirement_has_a_reason(self):
        for name, reason in dependencies.BUILD_ONLY_REQUIREMENTS.items():
            self.assertTrue(reason.strip(), name)


class DependencyCheckRuleTests(unittest.TestCase):
    def _repo(self, folder, requirements, main=_MAIN, build=_BUILD_SCRIPT):
        root = Path(folder)
        (root / "ost_visualizer").mkdir()
        (root / "ost_visualizer" / "main.py").write_text(main, encoding="utf-8")
        (root / "scripts").mkdir()
        for name in dependencies.BUILD_SCRIPTS:
            (root / name).write_text(build, encoding="utf-8")
        (root / "requirements.txt").write_text(requirements, encoding="utf-8")
        return root

    def _check(
        self,
        requirements,
        main=_MAIN,
        build=_BUILD_SCRIPT,
        qt=frozenset({"QtCore", "QtWidgets"}),
    ):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = self._repo(folder, requirements, main, build)
            original = dependencies.QT_MODULES
            dependencies.QT_MODULES = qt
            try:
                return dependencies.check(root)
            finally:
                dependencies.QT_MODULES = original

    def test_a_matching_repository_has_no_finding(self):
        self.assertEqual(self._check("pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n"), [])

    def test_an_import_whose_distribution_is_not_declared_is_reported(self):
        self.assertEqual(
            self._check("PySide6==6.10.2\nNuitka\npywin32\n"),
            [
                "ost_visualizer/main.py:2: 'pyodbc' needs 'pyodbc', which requirements.txt does not declare"
            ],
        )

    def test_a_lazy_import_counts_and_an_unknown_package_is_reported(self):
        main = (
            _MAIN
            + "\n\ndef later():\n    import importlib\n    importlib.import_module('requests')\n"
        )
        self.assertEqual(
            self._check("pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n", main=main),
            [
                "ost_visualizer/main.py:11: 'requests' is imported but has no entry in IMPORT_DISTRIBUTIONS"
            ],
        )

    def test_a_declared_package_that_nothing_imports_is_reported(self):
        self.assertEqual(
            self._check("pyodbc\nPySide6==6.10.2\nNuitka\npywin32\nhttpx  # unused\n"),
            [
                "requirements.txt: 'httpx' is declared but production code never imports it"
            ],
        )

    def test_a_qt_module_outside_the_declared_list_is_reported_both_ways(self):
        findings = self._check(
            "pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n",
            main=_MAIN + "from PySide6 import QtPdf\n",
            qt=frozenset({"QtCore", "QtWidgets", "QtSvg"}),
        )
        self.assertEqual(
            findings,
            [
                "ost_visualizer/main.py:7: PySide6.QtPdf is imported but not listed in QT_MODULES",
                "QT_MODULES: PySide6.QtSvg is listed but production code never imports it",
            ],
        )

    def test_a_module_the_desktop_build_excludes_is_reported_but_builtins_are_not(self):
        findings = self._check(
            "pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n",
            main=_MAIN + "import sqlite3\nimport win32ui\n",
        )
        self.assertEqual(
            findings,
            [
                "ost_visualizer/main.py:8: 'win32ui' is imported but has no entry in IMPORT_DISTRIBUTIONS",
                (
                    "ost_visualizer/main.py:7: 'sqlite3' is imported but build.ps1 "
                    "excludes 'sqlite3' with --nofollow-import-to"
                ),
                (
                    "ost_visualizer/main.py:8: 'win32ui' is imported but build.ps1 "
                    "excludes 'win32ui' with --nofollow-import-to"
                ),
            ],
        )

    def test_tls_and_platform_use_conflicts_with_the_dropped_plugins(self):
        main = (
            _MAIN
            + "from PySide6.QtNetwork import QSslSocket\nimport os\nos.environ['QT_QPA_PLATFORM'] = 'minimal'\n"
        )
        findings = self._check(
            "pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n",
            main=main,
            qt=frozenset({"QtCore", "QtWidgets", "QtNetwork"}),
        )
        self.assertEqual(
            findings,
            [
                "production code uses 'QSslSocket', but a build script drops the Qt tls plugins",
                "production code contains 'QT_QPA_PLATFORM', but a build script drops Qt platform plugins",
            ],
        )

    def test_mcp_helper_exclusions_do_not_count_against_the_desktop_app(self):
        self.assertEqual(
            self._check(
                "pyodbc\nPySide6==6.10.2\nNuitka\npywin32\n",
                main=_MAIN + "import ost_visualizer.presentation.texts\n",
            ),
            [],
        )

    def test_every_way_to_import_by_name_is_read(self):
        for line in (
            '__import__("requests")\n',
            'from importlib import import_module\nimport_module("requests")\n',
        ):
            with self.subTest(line=line):
                findings = self._check(_REQUIREMENTS, main=_MAIN + line)
                self.assertEqual([f.split(": ", 1)[1] for f in findings], [_UNKNOWN])

    def test_an_entry_script_is_production_code(self):
        for name in ("Visualizer.py", "McpServer.py", "McpTakeoffServer.py"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = self._repo(folder, _REQUIREMENTS)
                (root / name).write_text("import requests\n", encoding="utf-8")
                self.assertIn(f"{name}:1: {_UNKNOWN}", dependencies.check(root))

    def test_a_missing_build_tool_is_reported(self):
        self.assertEqual(
            self._check("pyodbc\nPySide6==6.10.2\npywin32\n"),
            ["BUILD_ONLY_REQUIREMENTS: 'Nuitka' is not in requirements.txt"],
        )

    def test_a_module_inside_an_excluded_package_is_reported(self):
        findings = self._check(_REQUIREMENTS, main=_MAIN + "import sqlite3.dbapi2\n")
        self.assertEqual(len(findings), 1)
        self.assertIn("excludes 'sqlite3'", findings[0])

    def test_every_tls_class_and_platform_choice_is_reported(self):
        for line, found in (
            ("x.QSslSocket()\n", "'QSslSocket'"),
            ("QDtls()\n", "'QDtls'"),
            ("x.QNetworkAccessManager()\n", "'QNetworkAccessManager'"),
            ("QNetworkRequest()\n", "'QNetworkRequest'"),
            ("x = 'QT_QPA_PLATFORM'\n", "'QT_QPA_PLATFORM'"),
            ("x = ['-platform']\n", "'-platform'"),
        ):
            with self.subTest(line=line):
                findings = self._check(_REQUIREMENTS, main=_MAIN + line)
                self.assertEqual(len(findings), 1, findings)
                self.assertIn(found, findings[0])

    def test_an_exclusion_in_one_build_script_is_enough(self):
        use = "import sqlite3\nx = 'QT_QPA_PLATFORM'\nQSslSocket()\n"
        plugins = _BUILD_SCRIPT.replace("plugins=tls", "plugins=other,tls")
        self.assertNotEqual(plugins, _BUILD_SCRIPT)
        for name in ("scripts/build.ps1", "scripts/build-visualizer.ps1"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = self._repo(folder, _REQUIREMENTS, _MAIN + use, build="")
                (root / name).write_text(plugins, encoding="utf-8")
                found = " ".join(
                    f for f in dependencies.check(root) if "QT_MODULES" not in f
                )
                for text in (
                    f"{Path(name).name} excludes 'sqlite3'",
                    "'QSslSocket'",
                    "'QT_QPA_PLATFORM'",
                ):
                    self.assertIn(text, found)

    def test_a_finding_ends_the_script_with_a_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(
                repo,
                {
                    "ost_visualizer/a.py": "import requests\n",
                    "requirements.txt": "",
                    "scripts/build.ps1": "",
                    "scripts/build-visualizer.ps1": "",
                },
            )
            self.assertEqual(script_exit_code(repo, "check_dependencies"), 1)


if __name__ == "__main__":
    unittest.main()
