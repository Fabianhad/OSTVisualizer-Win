import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from ost_visualizer.application.dtos.application_info import APPLICATION_VERSION
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT
from tools import nuitka_version_info
from tools.executables import powershell_executable

APPLICATION_INFO = REPO_ROOT / "ost_visualizer" / "application" / "dtos"
APPLICATION_INFO = APPLICATION_INFO / "application_info.py"
INSTALLER_CONFIG = REPO_ROOT / "installer" / "ostvisualizer.json"
MODULE = REPO_ROOT / "scripts" / "nuitka-version-info.psm1"

BAD_VERSIONS = (
    "1.4b1",
    "1.4-rc1",
    "1.4.2+local",
    "v1.4",
    "1",
    "1.2.3.4.5",
    "1.65536",
    "1..4",
    " 1.4",
    "1.4 ",
    "",
)

SCRIPT_BUILDS = {
    "build.ps1": (
        ("nuitkaArgs", "MainScript", "VisualizerVersionInfoArgs", "visualizer"),
        ("mcpNuitkaArgs", "McpScript", "McpVersionInfoArgs", "mcp"),
        ("takeoffNuitkaArgs", "TakeoffScript", "TakeoffVersionInfoArgs", "takeoff-mcp"),
    ),
    "build-visualizer.ps1": (
        ("NuitkaArgs", "MainScript", "VisualizerVersionInfoArgs", "visualizer"),
    ),
    "build-mcp.ps1": (("NuitkaArgs", "McpScript", "McpVersionInfoArgs", "mcp"),),
    "build-takeoff-mcp.ps1": (
        ("NuitkaArgs", "TakeoffScript", "TakeoffVersionInfoArgs", "takeoff-mcp"),
    ),
}


def expected_arguments(version_numbers: str, description: str, year: int):
    return [
        "--company-name=Fabian J",
        "--product-name=OST Visualizer",
        f"--file-version={version_numbers}",
        f"--product-version={version_numbers}",
        f"--copyright=(C) {year} Fabian J - Elastic License 2.0",
        f"--file-description={description}",
    ]


def write_application_info(folder: Path, text: str) -> Path:
    path = folder / "application_info.py"
    path.write_text(text, encoding="utf-8")
    return path


class WindowsFileVersionTests(unittest.TestCase):
    def test_a_two_to_four_part_version_is_padded_to_four_numbers(self):
        for version, expected in (
            ("1.4", "1.4.0.0"),
            ("1.4.2", "1.4.2.0"),
            ("3.0.0.12", "3.0.0.12"),
            ("10.65535", "10.65535.0.0"),
            ("0.9", "0.9.0.0"),
        ):
            with self.subTest(version=version):
                self.assertEqual(
                    nuitka_version_info.windows_file_version(version), expected
                )

    def test_a_version_windows_cannot_hold_fails_with_the_version_and_its_source(self):
        for version in BAD_VERSIONS:
            with (
                self.subTest(version=version),
                self.assertRaises(ValueError) as caught,
            ):
                nuitka_version_info.windows_file_version(version)
            message = str(caught.exception)
            self.assertIn(repr(version), message)
            self.assertIn("2 to 4 numbers", message)
            self.assertIn("APPLICATION_VERSION", message)

    def test_a_version_the_msi_build_refuses_is_refused_here_too(self):
        script = (REPO_ROOT / "build-msi.ps1").read_text(encoding="utf-8-sig")
        pattern = re.search(r"\$VersionPattern = '([^']+)'", script).group(1)
        for version in (*BAD_VERSIONS, "1.4", "1.4.2", "3.0.0.12", "10.65535"):
            msi_accepts = (
                re.fullmatch(pattern, f'APPLICATION_VERSION = "{version}"') is not None
            )
            try:
                nuitka_version_info.windows_file_version(version)
                exe_accepts = True
            except ValueError:
                exe_accepts = False
            with self.subTest(version=version):
                self.assertTrue(msi_accepts or not exe_accepts)
                self.assertEqual(exe_accepts, version not in BAD_VERSIONS)


class ApplicationVersionTests(unittest.TestCase):
    def test_the_version_is_read_from_application_info_without_importing_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_application_info(
                Path(folder), 'import missing_module\nAPPLICATION_VERSION = "2.7.1"\n'
            )
            self.assertEqual(
                nuitka_version_info.read_application_version(path), "2.7.1"
            )

    def test_a_file_without_a_literal_version_fails_naming_the_file(self):
        for text in (
            "OTHER = 1\n",
            'OTHER_VERSION = "9.9"\n',
            "APPLICATION_VERSION = make()\n",
        ):
            with tempfile.TemporaryDirectory() as folder:
                path = write_application_info(Path(folder), text)
                with self.subTest(text=text), self.assertRaises(ValueError) as caught:
                    nuitka_version_info.read_application_version(path)
                self.assertIn(str(path), str(caught.exception))

    def test_a_version_that_is_not_text_is_refused_naming_the_file(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = write_application_info(
                Path(folder), "holder.version = '9.9'\nAPPLICATION_VERSION = 1.4\n"
            )
            with self.assertRaises(ValueError) as caught:
                nuitka_version_info.read_application_version(path)
        self.assertIn(str(path), str(caught.exception))

    def test_the_default_source_is_the_one_application_info(self):
        self.assertEqual(nuitka_version_info.APPLICATION_INFO, APPLICATION_INFO)
        self.assertEqual(
            nuitka_version_info.read_application_version(), APPLICATION_VERSION
        )


class NuitkaArgumentTests(unittest.TestCase):
    def test_each_build_gets_every_version_field_for_several_versions(self):
        descriptions = {
            "visualizer": "OST Visualizer",
            "mcp": "OST Visualizer MCP server",
            "takeoff-mcp": "OST Visualizer AI takeoff MCP server",
        }
        self.assertEqual(set(nuitka_version_info.TARGETS), set(descriptions))
        for version, numbers in (
            ("1.4", "1.4.0.0"),
            ("1.4.2", "1.4.2.0"),
            ("2.0.0.7", "2.0.0.7"),
        ):
            for target, description in descriptions.items():
                with self.subTest(version=version, target=target):
                    self.assertEqual(
                        nuitka_version_info.nuitka_arguments(
                            target, version=version, year=2031
                        ),
                        expected_arguments(numbers, description, 2031),
                    )

    def test_no_trademark_is_written(self):
        arguments = nuitka_version_info.nuitka_arguments("visualizer", year=2026)
        self.assertFalse([a for a in arguments if a.startswith("--trademarks")])

    def test_an_unknown_target_is_refused(self):
        with self.assertRaises(KeyError):
            nuitka_version_info.nuitka_arguments("installer", year=2026)

    def test_a_bad_version_fails_before_any_argument_is_made(self):
        with self.assertRaises(ValueError):
            nuitka_version_info.nuitka_arguments(
                "visualizer", version="1.4b1", year=2026
            )

    def test_main_prints_one_argument_per_line_with_the_current_year(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = nuitka_version_info.main(["--target", "mcp"])
        self.assertEqual(code, 0)
        self.assertEqual(
            output.getvalue().splitlines(),
            nuitka_version_info.nuitka_arguments("mcp", year=datetime.now().year),
        )

    def test_main_reports_a_bad_version_on_stderr_and_prints_no_argument(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_application_info(
                Path(folder), 'APPLICATION_VERSION = "1.4-rc1"\n'
            )
            output, errors = io.StringIO(), io.StringIO()
            with (
                contextlib.redirect_stdout(output),
                contextlib.redirect_stderr(errors),
            ):
                code = nuitka_version_info.main(
                    ["--target", "visualizer", "--application-info", str(path)]
                )
        self.assertEqual(code, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("ERROR: ", errors.getvalue())
        self.assertIn("'1.4-rc1'", errors.getvalue())
        self.assertIn(str(path), errors.getvalue())


class SingleVersionSourceTests(unittest.TestCase):
    def test_exe_version_info_and_msi_agree_on_version_product_and_company(self):
        script = (REPO_ROOT / "build-msi.ps1").read_text(encoding="utf-8-sig")
        pattern = re.search(r"\$VersionPattern = '([^']+)'", script).group(1)
        msi_version = re.search(
            pattern, APPLICATION_INFO.read_text(encoding="utf-8")
        ).group(1)
        config = json.loads(INSTALLER_CONFIG.read_text(encoding="utf-8"))
        fields = dict(
            argument[2:].split("=", 1)
            for argument in nuitka_version_info.nuitka_arguments(
                "visualizer", year=2026
            )
        )
        padded = [*msi_version.split("."), "0", "0"][:4]
        self.assertEqual(fields["file-version"], ".".join(padded))
        self.assertEqual(fields["product-version"], ".".join(padded))
        self.assertEqual(config["version"], msi_version)
        self.assertEqual(fields["product-name"], config["product_name"])
        self.assertEqual(fields["company-name"], config["manufacturer"])
        self.assertEqual(fields["file-description"], config["product_name"])


def assignment_block(text: str, variable: str, entry: str) -> str:
    start = text.index(f"${variable} = @(")
    end = text.index(f"${entry}", start)
    return text[start:end]


class BuildScriptTests(unittest.TestCase):
    def test_every_nuitka_build_passes_the_version_info_of_its_exe(self):
        for name, builds in SCRIPT_BUILDS.items():
            text = (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn(
                "Import-Module (Join-Path $PSScriptRoot 'nuitka-version-info.psm1')",
                text,
            )
            for arguments, entry, version_info, target in builds:
                with self.subTest(script=name, arguments=arguments):
                    self.assertIn(
                        f"${version_info} = Get-NuitkaVersionInfoArguments "
                        f"-ProjectRoot $ProjectRoot -Target {target}\n",
                        text.replace("\r\n", "\n"),
                    )
                    block = assignment_block(text, arguments, entry)
                    self.assertIn(f"+ ${version_info} +", block)

    def test_the_version_is_checked_before_the_long_native_build(self):
        for name, builds in SCRIPT_BUILDS.items():
            text = (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")
            if "Invoke-NativeModuleBuild -ProjectRoot" not in text:
                continue
            native = text.index("Invoke-NativeModuleBuild -ProjectRoot")
            for _, _, version_info, _ in builds:
                with self.subTest(script=name, variable=version_info):
                    self.assertLess(text.index(f"${version_info} = "), native)


@skips.requires_powershell
class VersionInfoModuleTests(unittest.TestCase):
    def run_module(self, target: str, *extra: str):
        command = (
            f"Import-Module '{MODULE}' -Force; "
            f"$a = Get-NuitkaVersionInfoArguments -ProjectRoot '{REPO_ROOT}' "
            f"-Target {target} -PythonExe '{sys.executable}' {' '.join(extra)}; "
            '$a | ForEach-Object { Write-Output "<$_>" }'
        )
        return subprocess.run(
            [
                powershell_executable(),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command,
            ],
            check=False,
            capture_output=True,
            text=True,
            env=isolated_child_environment(self, PYTHONDONTWRITEBYTECODE="1"),
        )

    def test_the_module_returns_each_option_as_one_argument(self):
        result = self.run_module("visualizer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                f"<{argument}>"
                for argument in nuitka_version_info.nuitka_arguments(
                    "visualizer", year=datetime.now().year
                )
            ],
        )

    def test_a_bad_version_stops_the_build_with_the_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_application_info(
                Path(folder), 'APPLICATION_VERSION = "1.4b1"\n'
            )
            result = self.run_module("mcp", f"-ApplicationInfoPath '{path}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("<--", result.stdout)
        combined = result.stdout + result.stderr
        self.assertIn("'1.4b1'", combined)
        self.assertIn("Windows version information", combined)


if __name__ == "__main__":
    unittest.main()
