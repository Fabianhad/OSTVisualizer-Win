import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools import summarize_skips

LOG = """\
test_a (tests.m.T.test_a) ... ok
test_b (tests.m.T.test_b) ... skipped 'Requires Windows: run it on Windows.'
setUpClass (tests.m.Native) ... skipped 'Requires Qt: set it.'
test_c (tests.m.T.test_c) ... skipped "Requires a slot: 'Too many client tasks'; again."
test_d (tests.m.T.test_d) ... skipped (unreadable: FileNotFoundError): a.pdf
ok
test_e (tests.n.U.test_e) ... skipped 'Requires Windows: run it on Windows.'
test_f (tests.n.U.test_f) ... printed by the test
skipped 'Requires Qt: set it.'
"""


class SkippedTestsTests(unittest.TestCase):
    def test_tests_class_setups_and_quoted_reasons_are_read(self):
        found = summarize_skips.skipped_tests(LOG.splitlines())
        self.assertEqual(
            found,
            [
                ("tests.m.T.test_b", "Requires Windows: run it on Windows."),
                ("tests.m.Native.setUpClass", "Requires Qt: set it."),
                (
                    "tests.m.T.test_c",
                    "Requires a slot: 'Too many client tasks'; again.",
                ),
                ("tests.n.U.test_e", "Requires Windows: run it on Windows."),
                ("tests.n.U.test_f", "Requires Qt: set it."),
            ],
        )

    def test_the_report_groups_reasons_by_count_then_text(self):
        found = summarize_skips.skipped_tests(LOG.splitlines())
        self.assertEqual(
            summarize_skips.report(found),
            [
                "5 skipped",
                "    2  Requires Qt: set it.",
                "    2  Requires Windows: run it on Windows.",
                "    1  Requires a slot: 'Too many client tasks'; again.",
            ],
        )
        with_names = summarize_skips.report(found, names=True)
        self.assertEqual(
            with_names[1:4],
            [
                "    2  Requires Qt: set it.",
                "         tests.m.Native.setUpClass",
                "         tests.n.U.test_f",
            ],
        )

    def test_a_log_without_skips_reports_none(self):
        self.assertEqual(summarize_skips.report([]), ["0 skipped"])


class MainTests(unittest.TestCase):
    def test_main_prints_the_report_of_a_log_file(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "suite.log"
            log.write_text(LOG, encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = summarize_skips.main([str(log)])
        self.assertEqual(code, 0)
        self.assertTrue(output.getvalue().startswith("5 skipped\n"))

    def test_a_missing_log_is_refused(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = summarize_skips.main(["no/such/suite.log"])
        self.assertEqual(code, 2)
        self.assertIn("Not a file", output.getvalue())


if __name__ == "__main__":
    unittest.main()
