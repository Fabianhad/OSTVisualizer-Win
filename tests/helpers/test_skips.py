import importlib
import sys
import unittest
from unittest.mock import patch

from tests.helpers import skips

_unless = skips.unless
_skip_now = skips.skip_now


def _must_not_run() -> AssertionError:
    return AssertionError("must not run")


def _outcome(case_class, name):
    result = unittest.TestResult()
    unittest.TestSuite([case_class(name)]).run(result)
    return result


class UnlessTests(unittest.TestCase):
    def test_a_false_boolean_skips_a_test_with_the_given_reason(self):
        class Case(unittest.TestCase):
            @_unless(False, skips.WINDOWS)
            def test_a(self):
                raise _must_not_run()

        result = _outcome(Case, "test_a")
        self.assertEqual([reason for _test, reason in result.skipped], [skips.WINDOWS])

    def test_a_true_boolean_runs_the_test(self):
        ran = []

        class Case(unittest.TestCase):
            @_unless(True, skips.WINDOWS)
            def test_a(self):
                ran.append(True)

        result = _outcome(Case, "test_a")
        self.assertEqual((ran, result.skipped, result.errors), ([True], [], []))

    def test_a_callable_is_asked_only_when_the_test_runs(self):
        calls = []

        def condition():
            calls.append(True)
            return False

        class Case(unittest.TestCase):
            @_unless(condition, skips.ACCESS)
            def test_a(self):
                raise _must_not_run()

        self.assertEqual(calls, [])
        result = _outcome(Case, "test_a")
        self.assertEqual(calls, [True])
        self.assertEqual([reason for _test, reason in result.skipped], [skips.ACCESS])

    def test_a_class_condition_runs_before_the_class_setup_it_keeps(self):
        events = []

        @_unless(lambda: events.append("condition") or True, skips.ACCESS)
        class Kept(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                events.append("setUpClass")

            def test_a(self):
                events.append("test")

        result = _outcome(Kept, "test_a")
        self.assertEqual(events, ["condition", "setUpClass", "test"])
        self.assertEqual(result.skipped, [])

        @_unless(lambda: False, skips.ACCESS)
        class Skipped(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise _must_not_run()

            def test_a(self):
                raise _must_not_run()

        result = _outcome(Skipped, "test_a")
        self.assertEqual(result.errors, [])
        self.assertEqual([reason for _test, reason in result.skipped], [skips.ACCESS])

    def test_a_class_without_its_own_setup_still_reaches_the_base_setup(self):
        events = []

        class Base(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                events.append(cls.__name__)

        @_unless(lambda: True, skips.ACCESS)
        class Child(Base):
            def test_a(self):
                events.append("test")

        _outcome(Child, "test_a")
        self.assertEqual(events, ["Child", "test"])

    def test_an_unknown_reason_is_refused(self):
        for reason in ("", "set OSTV_X=1", skips.WINDOWS + " "):
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(ValueError, "not a skip reason"),
            ):
                _unless(True, reason)


class SkipNowTests(unittest.TestCase):
    def test_a_runtime_reason_skips(self):
        with self.assertRaises(unittest.SkipTest) as raised:
            _skip_now(skips.ACCESS_BUSY)
        self.assertEqual(str(raised.exception), skips.ACCESS_BUSY)

    def test_a_reason_known_before_the_run_is_refused(self):
        for reason in (skips.SLOW_TESTS, skips.WINDOWS, "anything"):
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(ValueError, "not a runtime skip reason"),
            ):
                _skip_now(reason)


class ReasonCatalogTests(unittest.TestCase):
    def test_every_switch_is_listed_with_a_reason_that_names_it(self):
        for name, reason in skips.SWITCHES:
            with self.subTest(name=name):
                self.assertIn(reason, skips.REASONS)
                self.assertIn(name.split("=")[0], reason)

    def test_the_reference_database_path_comes_only_from_its_variable(self):
        patch = importlib.import_module("unittest.mock").patch

        with patch.dict("os.environ", {"OSTV_REFERENCE_MDB": "  D:/copies/ref.mdb "}):
            self.assertEqual(skips.reference_mdb_path().as_posix(), "D:/copies/ref.mdb")


class RuffCommandTests(unittest.TestCase):
    def command(self, which, spec):
        with (
            patch.object(skips.shutil, "which", return_value=which) as found,
            patch.object(
                skips.importlib.util, "find_spec", return_value=spec
            ) as module,
        ):
            command = skips.ruff_command()
        return command, found.call_args_list, module.call_args_list

    def test_the_executable_on_path_is_used_first(self):
        command, found, module = self.command("C:/tools/ruff.exe", object())
        self.assertEqual(command, ("C:/tools/ruff.exe",))
        self.assertEqual([call.args for call in found], [("ruff",)])
        self.assertEqual(module, [])

    def test_without_the_executable_this_python_runs_the_installed_module(self):
        command, _found, module = self.command(None, object())
        self.assertEqual(command, (sys.executable, "-m", "ruff"))
        self.assertEqual([call.args for call in module], [("ruff",)])

    def test_ruff_installed_nowhere_gives_no_command(self):
        command, _found, _module = self.command(None, None)
        self.assertIsNone(command)

    def test_the_guard_skips_only_when_there_is_no_command(self):
        self.assertIn("installed", skips.RUFF)
        self.assertIn("python -m pip install ruff", skips.RUFF)


if __name__ == "__main__":
    unittest.main()
