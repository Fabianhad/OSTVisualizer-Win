import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


class SetupReproducibilityTests(unittest.TestCase):
    @skips.requires_powershell
    def _run_native_dependency_helper(
        self, command: str, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        powershell = shutil.which("powershell.exe")
        process_environment = isolated_child_environment(self)
        process_environment["OSTV_NATIVE_DEPENDENCY_MODULE"] = str(
            PROJECT_ROOT / "scripts" / "native-dependency-install.psm1"
        )
        process_environment.update(environment)
        return subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command,
            ],
            check=False,
            capture_output=True,
            text=True,
            env=process_environment,
        )

    def test_only_required_qt_version_is_pinned(self) -> None:
        requirements = {
            line.strip()
            for line in (PROJECT_ROOT / "requirements.txt")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        self.assertEqual(
            requirements,
            {
                "pyodbc",
                "PySide6==6.10.2",
                "Nuitka",
                "pywin32",
            },
        )

    def test_python_setup_propagates_installer_failure(self) -> None:
        script = (PROJECT_ROOT / "scripts" / "setup.ps1").read_text(encoding="utf-8")
        self.assertIn("$VenvPython -m pip install", script)
        install_at = script.index("$VenvPython -m pip install")
        exit_check_at = script.index("$LASTEXITCODE -ne 0", install_at)
        success_at = script.index('Write-Host "Python setup complete."', exit_check_at)
        self.assertLess(install_at, exit_check_at)
        self.assertLess(exit_check_at, success_at)

    def test_native_archives_are_versioned_and_sha256_verified(self) -> None:
        script = (PROJECT_ROOT / "scripts" / "setup-cpp.ps1").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("/releases/latest/", script)
        self.assertIn("releases/download/$PdfiumReleaseTag/pdfium-win-x64.tgz", script)
        self.assertIn("releases/download/v$QpdfVersion/$QpdfDirName.zip", script)
        expected_hashes = {
            "17c2f2fdb09607163304b19ee5724ac0ea71d244cd74c45d3a8e524396357f59",
            "8941870a604e7c87ed24566b038d46c24ce76616254d2383c578f60c0677f202",
        }
        self.assertEqual(
            set(re.findall(r"'[0-9a-f]{64}'", script)),
            {f"'{digest}'" for digest in expected_hashes},
        )
        self.assertIn(
            "Get-FileHash -LiteralPath $Destination -Algorithm SHA256", script
        )
        self.assertEqual(script.count("Invoke-VerifiedDownload -Url"), 2)
        self.assertEqual(script.count("Install-NativeDependencyDirectory"), 2)
        self.assertIn("Assert-PdfiumInstallation", script)
        self.assertIn("Assert-QpdfInstallation", script)

    def test_existing_native_dependency_must_match_the_pinned_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdfium = Path(tmp) / "pdfium"
            pdfium.mkdir()
            (pdfium / "VERSION").write_text(
                "MAJOR=145\nMINOR=0\nBUILD=1\nPATCH=0\n",
                encoding="ascii",
            )
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "Assert-PdfiumInstallation "
                "-Directory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-ExpectedVersion '146.0.7651.0'",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(pdfium),
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PDFium 145.0.1.0 is installed", result.stderr)

    def test_failed_native_dependency_preparation_never_owns_final_directory(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final_directory = root / "dependency"
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "try { "
                "Install-NativeDependencyDirectory "
                "-FinalDirectory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-PrepareDirectory { param($staging) "
                "Set-Content -LiteralPath (Join-Path $staging 'partial.txt') "
                "-Value 'partial'; throw 'controlled extraction failure' } "
                "-ValidateDirectory { param($directory) } | Out-Null; "
                "exit 10 "
                "} catch { "
                "if (Test-Path -LiteralPath $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY) "
                "{ exit 11 }; "
                "$remaining = @(Get-ChildItem -LiteralPath $env:OSTV_NATIVE_DEPENDENCY_ROOT "
                "-Filter '.dependency.staging-*'); "
                "if ($remaining.Count -ne 0) { exit 12 }; exit 0 }",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(final_directory),
                OSTV_NATIVE_DEPENDENCY_ROOT=str(root),
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_successful_native_dependency_preparation_commits_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final_directory = root / "dependency"
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "$prepare = { param($staging) "
                "$package = Join-Path $staging 'package'; "
                "New-Item -ItemType Directory -Path $package | Out-Null; "
                "Set-Content -LiteralPath (Join-Path $package 'VERSION') "
                "-Value '1.3'; return $package }; "
                "$validate = { param($directory) "
                "if ((Get-Content -LiteralPath (Join-Path $directory 'VERSION')) "
                "-ne '1.3') { throw 'invalid staged version' } }; "
                "$first = Install-NativeDependencyDirectory "
                "-FinalDirectory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-PrepareDirectory $prepare -ValidateDirectory $validate; "
                "$second = Install-NativeDependencyDirectory "
                "-FinalDirectory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-PrepareDirectory { throw 'must not prepare twice' } "
                "-ValidateDirectory $validate; "
                "if (-not $first -or $second) { exit 20 }; "
                "if (-not (Test-Path -LiteralPath "
                "(Join-Path $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY 'VERSION'))) "
                "{ exit 21 }; exit 0",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(final_directory),
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_concurrent_native_dependency_commit_cannot_nest_staged_package(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final_directory = root / "dependency"
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "try { "
                "Install-NativeDependencyDirectory "
                "-FinalDirectory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-PrepareDirectory { param($staging) "
                "$package = Join-Path $staging 'package'; "
                "New-Item -ItemType Directory -Path $package | Out-Null; "
                "Set-Content -LiteralPath (Join-Path $package 'VERSION') "
                "-Value 'staged'; "
                "New-Item -ItemType Directory "
                "-Path $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY | Out-Null; "
                "Set-Content -LiteralPath (Join-Path "
                "$env:OSTV_NATIVE_DEPENDENCY_DIRECTORY 'VERSION') "
                "-Value 'winner'; return $package } "
                "-ValidateDirectory { param($directory) } | Out-Null; exit 30 "
                "} catch { "
                "$winner = Get-Content -LiteralPath (Join-Path "
                "$env:OSTV_NATIVE_DEPENDENCY_DIRECTORY 'VERSION'); "
                "if ($winner -ne 'winner') { exit 31 }; "
                "if (Test-Path -LiteralPath (Join-Path "
                "$env:OSTV_NATIVE_DEPENDENCY_DIRECTORY 'package')) { exit 32 }; "
                "$remaining = @(Get-ChildItem -LiteralPath "
                "$env:OSTV_NATIVE_DEPENDENCY_ROOT "
                "-Filter '.dependency.staging-*'); "
                "if ($remaining.Count -ne 0) { exit 33 }; exit 0 }",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(final_directory),
                OSTV_NATIVE_DEPENDENCY_ROOT=str(root),
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_matching_pdfium_version_is_accepted(self) -> None:
        # Positive control for the pinned-version rejection test above: the
        # same helper accepts an installation whose VERSION equals the pin.
        with tempfile.TemporaryDirectory() as tmp:
            pdfium = Path(tmp) / "pdfium"
            pdfium.mkdir()
            (pdfium / "VERSION").write_text(
                "MAJOR=146\nMINOR=0\nBUILD=7651\nPATCH=0\n",
                encoding="ascii",
            )
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "Assert-PdfiumInstallation "
                "-Directory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-ExpectedVersion '146.0.7651.0'",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(pdfium),
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_existing_qpdf_must_match_the_pinned_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qpdf = Path(tmp) / "qpdf"
            version_file = qpdf / "lib" / "cmake" / "qpdf" / "QPDFConfigVersion.cmake"
            version_file.parent.mkdir(parents=True)
            version_file.write_text('set(PACKAGE_VERSION "12.3.1")\n', encoding="ascii")
            command = (
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "Assert-QpdfInstallation "
                "-Directory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-ExpectedVersion '%s'"
            )
            mismatch = self._run_native_dependency_helper(
                command % "12.3.2", OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(qpdf)
            )
            match = self._run_native_dependency_helper(
                command % "12.3.1", OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(qpdf)
            )
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn("QPDF 12.3.1 is installed; expected 12.3.2", mismatch.stderr)
        self.assertEqual(match.returncode, 0, match.stderr or match.stdout)

    def test_the_qt_sdk_must_exist_and_match_the_pyside_pin(self) -> None:
        command = (
            "$ErrorActionPreference = 'Stop'; "
            "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
            "try { Assert-QtInstallation -ProjectRoot $env:OSTV_ROOT } "
            "catch { [Console]::Out.WriteLine($_.Exception.Message); exit 3 }"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            sdk = Path(tmp) / "qt"
            root.mkdir()
            sdk.mkdir()
            (root / "requirements.txt").write_text(
                "pyodbc\nPySide6==6.10.2\n", encoding="ascii"
            )
            environment = {"OSTV_ROOT": str(root), "QT6_DIR": str(sdk)}
            missing = self._run_native_dependency_helper(command, **environment)
            widgets = sdk / "lib/cmake/Qt6Widgets/Qt6WidgetsConfig.cmake"
            widgets.parent.mkdir(parents=True)
            widgets.write_text("", encoding="ascii")
            version = sdk / "include/QtCore/qtcoreversion.h"
            version.parent.mkdir(parents=True)
            version.write_text('#define QTCORE_VERSION_STR "6.9.3"\n', "ascii")
            mismatch = self._run_native_dependency_helper(command, **environment)
            version.write_text('#define QTCORE_VERSION_STR "6.10.2"\n', "ascii")
            match = self._run_native_dependency_helper(command, **environment)
        advice = "Install Qt 6.10.2 for MSVC 2022 64-bit"
        self.assertEqual(missing.returncode, 3, missing.stderr)
        self.assertIn(f"No Qt SDK with Qt Widgets was found at {sdk}", missing.stdout)
        self.assertIn(advice, missing.stdout)
        self.assertEqual(mismatch.returncode, 3, mismatch.stderr)
        self.assertIn("is version 6.9.3, but PySide6 6.10.2 needs", mismatch.stdout)
        self.assertIn(advice, mismatch.stdout)
        self.assertEqual(match.returncode, 0, match.stderr or match.stdout)
        self.assertEqual(match.stdout.strip(), "6.10.2")

    def test_native_builds_check_the_qt_sdk_before_they_download_or_build(
        self,
    ) -> None:
        for name, later in (
            ("setup-cpp.ps1", "Invoke-VerifiedDownload -Url"),
            ("native-module-build.psm1", "cmake --build"),
        ):
            with self.subTest(script=name):
                script = (PROJECT_ROOT / "scripts" / name).read_text(encoding="utf-8")
                self.assertLess(
                    script.index("Assert-QtInstallation -ProjectRoot $ProjectRoot"),
                    script.index(later),
                )

    def test_staged_dependency_failing_validation_is_never_committed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final_directory = root / "dependency"
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "try { "
                "Install-NativeDependencyDirectory "
                "-FinalDirectory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-PrepareDirectory { param($staging) "
                "$package = Join-Path $staging 'package'; "
                "New-Item -ItemType Directory -Path $package | Out-Null; "
                "return $package } "
                "-ValidateDirectory { param($directory) "
                "throw 'staged validation failure' } | Out-Null; exit 40 "
                "} catch { "
                "if ($_.Exception.Message -ne 'staged validation failure') "
                "{ exit 41 }; "
                "if (Test-Path -LiteralPath $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY) "
                "{ exit 42 }; "
                "$remaining = @(Get-ChildItem -LiteralPath "
                "$env:OSTV_NATIVE_DEPENDENCY_ROOT -Filter '.dependency.staging-*'); "
                "if ($remaining.Count -ne 0) { exit 43 }; exit 0 }",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(final_directory),
                OSTV_NATIVE_DEPENDENCY_ROOT=str(root),
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_preparation_cannot_return_a_directory_outside_its_staging_area(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final_directory = root / "dependency"
            result = self._run_native_dependency_helper(
                "Import-Module $env:OSTV_NATIVE_DEPENDENCY_MODULE -Force; "
                "try { "
                "Install-NativeDependencyDirectory "
                "-FinalDirectory $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY "
                "-PrepareDirectory { param($staging) "
                "return $env:OSTV_NATIVE_DEPENDENCY_ROOT } "
                "-ValidateDirectory { param($directory) } | Out-Null; exit 50 "
                "} catch { "
                "if ($_.Exception.Message -notlike '*escaped its staging directory*') "
                "{ exit 51 }; "
                "if (Test-Path -LiteralPath $env:OSTV_NATIVE_DEPENDENCY_DIRECTORY) "
                "{ exit 52 }; exit 0 }",
                OSTV_NATIVE_DEPENDENCY_DIRECTORY=str(final_directory),
                OSTV_NATIVE_DEPENDENCY_ROOT=str(root),
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_native_extractor_failure_is_not_reported_as_success(self) -> None:
        script = (PROJECT_ROOT / "scripts" / "setup-cpp.ps1").read_text(
            encoding="utf-8"
        )
        extract_at = script.index("tar -xzf")
        exit_check_at = script.index("$LASTEXITCODE -ne 0", extract_at)
        success_at = script.index("PDFium downloaded to", exit_check_at)
        self.assertLess(extract_at, exit_check_at)
        self.assertLess(exit_check_at, success_at)


if __name__ == "__main__":
    unittest.main()
