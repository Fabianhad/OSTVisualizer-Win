import logging
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.infrastructure.hardware import hwid_generator
from ost_visualizer.infrastructure.logging.logger_factory import LoggerFactory
from tests.helpers.app_composition import MACHINE_FOLDER, compose_isolated_application


class ComposeIsolatedApplicationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(LoggerFactory, "configure"))
        self.stack.enter_context(
            patch.object(
                LoggerFactory,
                "get_logger",
                return_value=logging.getLogger("test.app_composition"),
            )
        )

    def test_the_license_reads_and_pins_the_identity_in_the_folder_of_the_test(self):
        with patch(
            "win32com.shell.shell.SHGetKnownFolderPath",
            side_effect=AssertionError("the real machine folder was asked for"),
        ) as real_folder:
            container = compose_isolated_application(self.stack, self.home)
            self.addCleanup(container.get("app_controller").cleanup)
            container.get("license_orchestrator")._ensure_hwid()
        real_folder.assert_not_called()
        pinned = self.home / MACHINE_FOLDER / "hardware_identity_v1.json"
        self.assertTrue(pinned.is_file())
        self.assertEqual(Path.home(), self.home)

    def test_closing_the_stack_ends_the_isolation(self):
        real_home, real_machine = Path.home(), hwid_generator.get_machine_app_data_dir
        container = compose_isolated_application(self.stack, self.home)
        self.assertIsNot(hwid_generator.get_machine_app_data_dir, real_machine)
        container.get("app_controller").cleanup()
        self.stack.close()
        self.assertEqual(Path.home(), real_home)
        self.assertIs(hwid_generator.get_machine_app_data_dir, real_machine)


if __name__ == "__main__":
    unittest.main()
