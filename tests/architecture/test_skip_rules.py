"""Every skip goes through tests/helpers/skips.py with one of its reasons."""

import ast
import unittest
import warnings

from tests.helpers import skips
from tests.paths import TESTS_ROOT

_HELPER = TESTS_ROOT / "helpers" / "skips.py"
_RAW_SKIP_NAMES = {"skip", "skipIf", "skipUnless", "expectedFailure", "SkipTest"}


def _skips_constant(node):
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "skips"
    ):
        value = getattr(skips, node.attr, None)
        if isinstance(value, str):
            return value
    return None


def _parse(source):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        warnings.simplefilter("ignore", DeprecationWarning)
        return ast.parse(source)


def skip_rule_findings(source, label="<source>"):
    findings = []
    for node in ast.walk(_parse(source)):
        line = f"{label}:{getattr(node, 'lineno', 0)}"
        if isinstance(node, ast.ImportFrom) and node.module == "unittest":
            findings.extend(
                f"{line}: imports unittest.{alias.name}"
                for alias in node.names
                if alias.name in _RAW_SKIP_NAMES
            )
        if isinstance(node, ast.Attribute) and node.attr in _RAW_SKIP_NAMES:
            owner = node.value
            if isinstance(owner, ast.Name) and owner.id in {"unittest", "pytest"}:
                if node.attr == "SkipTest" and not _is_raised_or_called(source, node):
                    continue
                findings.append(f"{line}: {owner.id}.{node.attr}")
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr == "skipTest":
            findings.append(f"{line}: skipTest() in a test body")
        if isinstance(function, ast.Name) and function.id == "SkipTest":
            findings.append(f"{line}: SkipTest() raised directly")
        if (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and function.value.id == "skips"
            and function.attr in {"unless", "skip_now"}
        ):
            arguments = node.args
            reason_node = arguments[-1] if arguments else None
            reason = _skips_constant(reason_node)
            if reason not in skips.REASONS:
                findings.append(f"{line}: skips.{function.attr} without a skips reason")
            elif function.attr == "skip_now" and reason not in skips.RUNTIME_REASONS:
                findings.append(
                    f"{line}: skips.skip_now for a condition known before the "
                    "test runs; use a decorator on the class or the test"
                )
    return findings


def _is_raised_or_called(source, attribute):
    for node in ast.walk(_parse(source)):
        if isinstance(node, ast.Call) and _same(node.func, attribute):
            return True
        if (
            isinstance(node, ast.Raise)
            and node.exc is not None
            and _same(node.exc, attribute)
        ):
            return True
    return False


def _same(left, right):
    return (
        getattr(left, "lineno", None) == right.lineno
        and getattr(left, "col_offset", None) == right.col_offset
        and ast.dump(left) == ast.dump(right)
    )


class SkipRuleTests(unittest.TestCase):
    def test_no_test_module_skips_outside_the_skips_helper(self):
        findings = []
        for path in sorted(TESTS_ROOT.rglob("*.py")):
            if path == _HELPER:
                continue
            source = path.read_text(encoding="utf-8")
            if (
                "skip" not in source.casefold()
                and "expectedfailure" not in source.casefold()
            ):
                continue
            label = path.relative_to(TESTS_ROOT).as_posix()
            findings.extend(skip_rule_findings(source, label))
        self.assertEqual(findings, [])

    def test_every_reason_says_what_it_requires_and_how_to_enable_it(self):
        self.assertTrue(skips.REASONS)
        for reason in sorted(skips.REASONS):
            with self.subTest(reason=reason):
                self.assertTrue(reason.startswith("Requires "))
                self.assertIn(": ", reason)
                self.assertTrue(reason.endswith("."))
        self.assertTrue(skips.RUNTIME_REASONS < skips.REASONS)
        for _name, reason in skips.SWITCHES:
            self.assertIn(reason, skips.REASONS)


class SkipRuleScannerSelfTests(unittest.TestCase):
    def test_raw_unittest_skips_are_reported(self):
        cases = {
            "@unittest.skip('x')\ndef test_a(): pass\n": "unittest.skip",
            "@unittest.skipIf(True, 'x')\ndef test_a(): pass\n": "unittest.skipIf",
            "@unittest.skipUnless(True, 'x')\nclass T: pass\n": "unittest.skipUnless",
            "@unittest.expectedFailure\ndef test_a(): pass\n": "unittest.expectedFailure",
            "raise unittest.SkipTest('x')\n": "unittest.SkipTest",
            "def f(self):\n    self.skipTest('x')\n": "skipTest() in a test body",
            "from unittest import skipIf\n": "imports unittest.skipIf",
            "from unittest import SkipTest\nraise SkipTest('x')\n": "SkipTest() raised",
            "pytest.skip('x')\n": "pytest.skip",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                findings = skip_rule_findings(source)
                self.assertTrue(findings)
                self.assertIn(expected, " ".join(findings))

    def test_skips_calls_need_a_constant_and_runtime_skips_a_runtime_reason(self):
        self.assertEqual(
            skip_rule_findings("@skips.unless(flag, skips.WINDOWS)\ndef t(): pass\n"),
            [],
        )
        self.assertEqual(skip_rule_findings("skips.skip_now(skips.ACCESS_BUSY)\n"), [])
        self.assertIn(
            "without a skips reason",
            " ".join(skip_rule_findings("skips.unless(flag, 'Requires x: y.')\n")),
        )
        self.assertIn(
            "without a skips reason",
            " ".join(skip_rule_findings("skips.skip_now(skips.NOT_A_REASON)\n")),
        )
        self.assertIn(
            "use a decorator",
            " ".join(skip_rule_findings("skips.skip_now(skips.SLOW_TESTS)\n")),
        )

    def test_mentioning_skip_test_without_raising_it_is_allowed(self):
        source = (
            "with self.assertRaises(unittest.SkipTest):\n    pass\n"
            "@skips.requires_windows\ndef test_a(): pass\n"
        )
        self.assertEqual(skip_rule_findings(source), [])


if __name__ == "__main__":
    unittest.main()
