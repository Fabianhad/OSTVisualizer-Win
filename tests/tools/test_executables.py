import ctypes
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import executables


class GitExecutableTests(unittest.TestCase):
    def setUp(self):
        executables.git_executable.cache_clear()
        self.addCleanup(executables.git_executable.cache_clear)

    def test_git_is_the_absolute_path_that_a_path_search_finds(self):
        with patch.object(
            executables.shutil, "which", return_value=r"C:\Tools\Git\bin\git.EXE"
        ) as which:
            self.assertEqual(executables.git_executable(), r"C:\Tools\Git\bin\git.EXE")
            self.assertEqual(executables.git_executable(), r"C:\Tools\Git\bin\git.EXE")
        which.assert_called_once_with("git")

    def test_a_missing_git_raises_file_not_found_naming_it(self):
        with (
            patch.object(executables.shutil, "which", return_value=None),
            self.assertRaises(FileNotFoundError) as raised,
        ):
            executables.git_executable()
        self.assertEqual(str(raised.exception), "git was not found on PATH")


class WixExecutableTests(unittest.TestCase):
    def setUp(self):
        executables.wix_executable.cache_clear()
        self.addCleanup(executables.wix_executable.cache_clear)

    def test_wix_is_the_absolute_path_that_a_path_search_finds(self):
        with patch.object(
            executables.shutil, "which", return_value=r"C:\Tools\wix.exe"
        ) as which:
            self.assertEqual(executables.wix_executable(), r"C:\Tools\wix.exe")
            self.assertEqual(executables.wix_executable(), r"C:\Tools\wix.exe")
        which.assert_called_once_with("wix")

    def test_a_missing_wix_raises_file_not_found_naming_it(self):
        with (
            patch.object(executables.shutil, "which", return_value=None),
            self.assertRaises(FileNotFoundError) as raised,
        ):
            executables.wix_executable()
        self.assertEqual(str(raised.exception), "wix was not found on PATH")


class PowershellExecutableTests(unittest.TestCase):
    def test_powershell_comes_from_the_windows_system_folder(self):
        buffer = ctypes.create_unicode_buffer(32767)
        ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
        expected = Path(buffer.value, "WindowsPowerShell", "v1.0", "powershell.exe")
        self.assertEqual(executables.powershell_executable(), str(expected))
        self.assertTrue(Path(executables.powershell_executable()).is_absolute())

    def test_the_system_folder_does_not_follow_the_environment(self):
        with patch.dict(os.environ, {"SystemRoot": r"Z:\Elsewhere"}):
            path = executables.powershell_executable()
        self.assertFalse(path.upper().startswith("Z:"))

    def test_a_failed_system_folder_lookup_raises_the_windows_error(self):
        with (
            patch.object(
                executables.ctypes.windll.kernel32,
                "GetSystemDirectoryW",
                return_value=0,
            ),
            self.assertRaises(OSError),
        ):
            executables.powershell_executable()


if __name__ == "__main__":
    unittest.main()
