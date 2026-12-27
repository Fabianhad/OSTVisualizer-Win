import fnmatch
import io
import os
import re
import subprocess
import tempfile
import tokenize
import tomllib
import unittest
from pathlib import Path

from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT

ENTRY_SCRIPTS = ("Visualizer.py", "McpServer.py", "McpTakeoffServer.py")
SCANNED_ROOTS = ("ost_visualizer", "sql_server", "tests", "tools")
SKIPPED_DIRECTORIES = frozenset(
    {
        ".claude",
        ".git",
        ".venv",
        "__pycache__",
        "dist_mcp",
        "dist_takeoff_mcp",
        "dist_visualizer",
        "ostv_corpus",
        "scratch",
        "scratchpad",
        "venv",
    }
)
SKIPPED_PATHS = (
    "build",
    "cpp_extensions/build",
    "cpp_extensions/vendor",
    "cpp_extensions/pdfium",
    "cpp_extensions/qpdf*",
)
SUPPRESSION_PATTERN = re.compile(
    r"#\s*(?:noqa\b|type\s*:|(?:fmt|yapf|ruff|isort|flake8)\s*:)", re.IGNORECASE
)
PER_FILE_KEYS = ("per-file-ignores", "extend-per-file-ignores")
RULE_KEYS = ("select", "extend-select", "ignore", "extend-ignore")
EXCLUSION_KEYS = ("exclude", "extend-exclude", "include")
CONFIGURATION_FILES = frozenset({"ruff.toml", ".ruff.toml", "pyproject.toml"})
# A rule family leaves this list, or a rule joins the ignored ones, only by a
# change here that gives its reason in ruff.toml.
KNOWN_RULES = {
    "lint.select": [
        "A",
        "B",
        "C4",
        "E",
        "EM",
        "ERA",
        "F",
        "FLY",
        "FURB",
        "I",
        "ICN",
        "ISC",
        "LOG",
        "PERF",
        "PGH",
        "PIE",
        "PL",
        "RET",
        "RSE",
        "RUF",
        "S",
        "SIM",
        "SLOT",
        "T20",
        "TC",
        "TRY",
        "UP",
        "W",
    ],
    "lint.ignore": ["S603"],
}
KNOWN_EXCLUSIONS = {
    "extend-exclude": [
        "./build",
        "dist_visualizer",
        "dist_mcp",
        "dist_takeoff_mcp",
        "cpp_extensions/build",
        "cpp_extensions/vendor",
        "cpp_extensions/pdfium",
        "cpp_extensions/qpdf*",
        "venv",
        ".venv",
        "__pycache__",
        ".claude",
        "ostv_corpus",
        "scratch",
        "scratchpad",
    ]
}


def suppression_comments(source: str, label: str) -> list[str]:
    findings = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT:
            continue
        if SUPPRESSION_PATTERN.search(token.string):
            findings.append(f"{label}:{token.start[0]}: {token.string}")
    return findings


def _skipped(folder: Path, root: Path) -> bool:
    label = folder.relative_to(root).as_posix()
    return folder.name in SKIPPED_DIRECTORIES or any(
        fnmatch.fnmatch(label, pattern) for pattern in SKIPPED_PATHS
    )


def python_files():
    for root in SCANNED_ROOTS:
        for folder, directories, files in os.walk(REPO_ROOT / root):
            directories[:] = sorted(
                name
                for name in directories
                if not _skipped(Path(folder) / name, REPO_ROOT)
            )
            for name in sorted(files):
                if name.endswith(".py"):
                    yield REPO_ROOT / folder / name
    for name in ENTRY_SCRIPTS:
        yield REPO_ROOT / name


def per_file_rule_tables(configuration: dict) -> list[str]:
    sections = (("", configuration), ("lint", configuration.get("lint", {})))
    return [
        f"{section_name}.{key}".lstrip(".")
        for section_name, section in sections
        for key in PER_FILE_KEYS
        if key in section
    ]


def rule_tables(configuration: dict) -> dict[str, list[str]]:
    sections = (("", configuration), ("lint", configuration.get("lint", {})))
    return {
        f"{name}.{key}".lstrip("."): section[key]
        for name, section in sections
        for key in RULE_KEYS
        if key in section
    }


def exclusion_tables(configuration: dict) -> dict[str, list[str]]:
    sections = ("", "lint", "format")
    return {
        f"{name}.{key}".lstrip("."): section[key]
        for name in sections
        for section in [configuration.get(name, {}) if name else configuration]
        for key in EXCLUSION_KEYS
        if key in section
    }


def inherited_configuration(configuration: dict) -> list[str]:
    return [configuration["extend"]] if "extend" in configuration else []


def configuration_files(root: Path) -> list[str]:
    found = []
    for folder, directories, files in os.walk(root):
        directories[:] = [
            name for name in directories if not _skipped(Path(folder) / name, root)
        ]
        found.extend(
            (Path(folder) / name).relative_to(root).as_posix()
            for name in files
            if name in CONFIGURATION_FILES
        )
    return sorted(found)


@skips.requires_ruff
class RuffGuardTests(unittest.TestCase):
    def run_ruff(self, *arguments):
        return subprocess.run(
            [*skips.ruff_command(), *arguments, "--no-cache", "."],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
            env=isolated_child_environment(self),
        )

    def test_the_enforced_lint_rules_find_nothing(self):
        result = self.run_ruff("check", "--quiet")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_every_python_file_keeps_the_ruff_format(self):
        result = self.run_ruff("format", "--check", "--quiet")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_every_python_file_ruff_checks_is_scanned_for_comments(self):
        result = self.run_ruff("check", "--show-files")
        checked = {
            Path(line).relative_to(REPO_ROOT).as_posix()
            for line in result.stdout.splitlines()
            if line.endswith(".py")
        }
        scanned = {path.relative_to(REPO_ROOT).as_posix() for path in python_files()}
        self.assertIn("tests/architecture/test_ruff_guard.py", checked)
        self.assertEqual(sorted(checked - scanned), [])


class RuffConfigurationTests(unittest.TestCase):
    def configuration(self):
        with (REPO_ROOT / "ruff.toml").open("rb") as handle:
            return tomllib.load(handle)

    def test_the_formatter_keeps_each_file_line_ending(self):
        self.assertEqual(self.configuration()["format"]["line-ending"], "auto")

    def test_every_file_follows_the_same_rules(self):
        self.assertEqual(per_file_rule_tables(self.configuration()), [])

    def test_only_the_known_rules_are_selected_and_ignored(self):
        self.assertEqual(rule_tables(self.configuration()), KNOWN_RULES)

    def test_only_the_known_folders_are_left_out(self):
        self.assertEqual(exclusion_tables(self.configuration()), KNOWN_EXCLUSIONS)

    def test_the_rules_come_from_no_other_file(self):
        self.assertEqual(inherited_configuration(self.configuration()), [])

    def test_the_root_file_is_the_only_configuration(self):
        self.assertEqual(configuration_files(REPO_ROOT), ["ruff.toml"])

    def test_no_python_file_silences_a_rule_with_a_comment(self):
        findings = []
        for path in python_files():
            label = path.relative_to(REPO_ROOT).as_posix()
            findings.extend(
                suppression_comments(path.read_text(encoding="utf-8"), label)
            )
        self.assertEqual(findings, [])


class SuppressionScannerSelfTests(unittest.TestCase):
    def test_suppression_comments_are_reported_and_plain_text_is_not(self):
        source = (
            "import os  # noqa: F401\n"
            "value = 1  # type: ignore[assignment]\n"
            "text = '# noqa inside a string'\n"
            "# fmt: off\n"
            "x = 2  # NOQA: E402\n"
            "y = []  # type: list[int]\n"
            "# the record type is read once\n"
            "z = 3  # fmt: skip\n"
            "import re  # ruff: ignore[F401]\n"
            "# ruff: file-ignore[F401]\n"
            "# ruff: disable[F401]\n"
            "# ruff: enable[F401]\n"
            "# yapf: disable\n"
            "# ruff: noqa\n"
            "# ruff is the only linter\n"
            "# flake8: noqa\n"
            "# flake8: noqa: F401\n"
            "# isort: skip_file\n"
        )
        self.assertEqual(
            suppression_comments(source, "x.py"),
            [
                "x.py:1: # noqa: F401",
                "x.py:2: # type: ignore[assignment]",
                "x.py:4: # fmt: off",
                "x.py:5: # NOQA: E402",
                "x.py:6: # type: list[int]",
                "x.py:8: # fmt: skip",
                "x.py:9: # ruff: ignore[F401]",
                "x.py:10: # ruff: file-ignore[F401]",
                "x.py:11: # ruff: disable[F401]",
                "x.py:12: # ruff: enable[F401]",
                "x.py:13: # yapf: disable",
                "x.py:14: # ruff: noqa",
                "x.py:16: # flake8: noqa",
                "x.py:17: # flake8: noqa: F401",
                "x.py:18: # isort: skip_file",
            ],
        )

    def test_every_configuration_file_outside_the_skipped_folders_is_found(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in (
                "ruff.toml",
                "ost_visualizer/ruff.toml",
                "ost_visualizer/domain/.ruff.toml",
                "tools/pyproject.toml",
                "tools/other.toml",
                "tests/integration/build/ruff.toml",
                "build/ruff.toml",
                "cpp_extensions/vendor/pyproject.toml",
                "cpp_extensions/qpdf-1/pyproject.toml",
                "venv/pyproject.toml",
            ):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("", encoding="utf-8")
            self.assertEqual(
                configuration_files(root),
                [
                    "ost_visualizer/domain/.ruff.toml",
                    "ost_visualizer/ruff.toml",
                    "ruff.toml",
                    "tests/integration/build/ruff.toml",
                    "tools/pyproject.toml",
                ],
            )

    def test_a_configuration_taken_from_another_file_is_found(self):
        self.assertEqual(
            inherited_configuration({"extend": "other.toml", "lint": {}}),
            ["other.toml"],
        )

    def test_every_way_to_choose_rules_is_found(self):
        keys = ("select", "extend-select", "ignore", "extend-ignore")
        section = {key: [key.upper()] for key in keys}
        self.assertEqual(
            rule_tables({**section, "lint": {**section, "exclude": ["a"]}}),
            {
                f"{prefix}{key}": [key.upper()]
                for prefix in ("", "lint.")
                for key in keys
            },
        )

    def test_every_way_to_leave_files_out_is_found(self):
        self.assertEqual(
            exclusion_tables(
                {
                    "exclude": ["a"],
                    "extend-exclude": ["b"],
                    "lint": {"exclude": ["c"], "select": ["F"]},
                    "format": {"exclude": ["d"]},
                    "include": ["e"],
                    "extend-include": ["f"],
                }
            ),
            {
                "exclude": ["a"],
                "extend-exclude": ["b"],
                "lint.exclude": ["c"],
                "format.exclude": ["d"],
                "include": ["e"],
            },
        )

    def test_the_scan_covers_production_tests_tools_and_entry_scripts(self):
        labels = {path.relative_to(REPO_ROOT).parts[0] for path in python_files()}
        self.assertEqual(
            labels,
            {
                "ost_visualizer",
                "sql_server",
                "tests",
                "tools",
                "Visualizer.py",
                "McpServer.py",
                "McpTakeoffServer.py",
            },
        )

    def test_the_scan_includes_this_guard_and_skips_generated_folders(self):
        labels = {path.relative_to(REPO_ROOT).as_posix() for path in python_files()}
        for label in (
            "tests/architecture/test_ruff_guard.py",
            "tests/integration/build/test_msi_package.py",
            "ost_visualizer/presentation/utils/vendor/qt_themes/theme_colors.py",
        ):
            self.assertIn(label, labels)
        self.assertFalse(
            any(set(label.split("/")) & SKIPPED_DIRECTORIES for label in labels)
        )

    def test_per_file_rule_tables_are_found_at_top_level_and_under_lint(self):
        configuration = {
            "per-file-ignores": {"tests/*": ["F401"]},
            "lint": {
                "per-file-ignores": {"tools/x.py": ["E402"]},
                "extend-per-file-ignores": {"a.py": ["E501"]},
            },
        }
        self.assertEqual(
            per_file_rule_tables(configuration),
            [
                "per-file-ignores",
                "lint.per-file-ignores",
                "lint.extend-per-file-ignores",
            ],
        )
        self.assertEqual(per_file_rule_tables({"lint": {"ignore": ["E501"]}}), [])


if __name__ == "__main__":
    unittest.main()
