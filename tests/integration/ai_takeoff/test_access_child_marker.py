"""The per-test Access child process and its marker variable.

run_in_access_child starts a fresh Python process for one Access test and
marks it with OSTV_AI_TAKEOFF_ACCESS_CHILD. The marker names the test the child
runs, so only that child runs the body in-process. A marker set anywhere else
(a developer shell or a CI job that exported it) used to make every Access test
run in the parent, where the Access engine runs out of client tasks after a few
dozen generated databases and the failures surface far away ("Too many client
tasks", "The database rejected the change."). It now fails at once and says
which variable to unset. No database is opened here: the child is replaced by a
recorded subprocess.run.
"""

import os
import subprocess
import unittest
from unittest.mock import patch

from tests.integration.ai_takeoff import access_app_support
from tests.integration.ai_takeoff.access_app_support import (
    CHILD_ENV,
    run_in_access_child,
)


class AccessChildMarkerTests(unittest.TestCase):
    def run_recorded(self):
        calls = []

        def record(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, "", "")

        with patch.object(access_app_support.subprocess, "run", record):
            ran_in_child = run_in_access_child(self)
        return ran_in_child, calls

    def test_without_a_marker_the_test_runs_in_a_child_marked_with_its_id(self):
        with patch.dict(os.environ):
            os.environ.pop(CHILD_ENV, None)
            ran_in_child, calls = self.run_recorded()
        self.assertTrue(ran_in_child)
        ((command, kwargs),) = calls
        self.assertEqual(command[-1], self.id())
        self.assertEqual(kwargs["env"][CHILD_ENV], self.id())

    def test_the_child_started_for_this_test_runs_its_body(self):
        with patch.dict(os.environ, {CHILD_ENV: self.id()}):
            ran_in_child, calls = self.run_recorded()
        self.assertFalse(ran_in_child)
        self.assertEqual(calls, [])

    def test_a_marker_left_in_the_environment_fails_early_and_names_it(self):
        for leaked in ("1", "tests.other.Module.test_something", ""):
            with (
                self.subTest(leaked=leaked),
                patch.dict(os.environ, {CHILD_ENV: leaked}),
            ):
                with self.assertRaises(AssertionError) as raised:
                    self.run_recorded()
                message = str(raised.exception)
                self.assertIn(CHILD_ENV, message)
                self.assertIn("unset", message)


if __name__ == "__main__":
    unittest.main()
