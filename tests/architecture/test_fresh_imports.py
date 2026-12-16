"""Modules that sit in an import cycle must import on their own.
Inside one test run another module is usually imported first and hides a
cycle, so each module here is imported in a fresh interpreter.
"""

import subprocess
import sys
import tempfile
import unittest

from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT

FRESH_IMPORT_MODULES = (
    "ost_visualizer.presentation.visualization.assets.tower_crane_models",
    "ost_visualizer.presentation.visualization.assets.tower_crane_layout",
    "ost_visualizer.presentation.main_window",
)


class FreshImportTests(unittest.TestCase):
    def test_each_module_imports_in_a_fresh_interpreter(self):
        with tempfile.TemporaryDirectory() as home:
            environment = isolated_child_environment(
                self,
                profile=home,
                PYTHONDONTWRITEBYTECODE="1",
                QT_QPA_PLATFORM="offscreen",
            )
            for module in FRESH_IMPORT_MODULES:
                with self.subTest(module=module):
                    completed = subprocess.run(
                        [sys.executable, "-B", "-c", f"import {module}"],
                        cwd=REPO_ROOT,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=120,
                        check=False,
                    )
                    self.assertEqual(
                        completed.returncode,
                        0,
                        completed.stderr.strip().splitlines()[-1:],
                    )


if __name__ == "__main__":
    unittest.main()
