import os
import tempfile
import unittest
from pathlib import Path

from ost_visualizer.domain.utils.file_beside import create_file_beside
from tests.helpers.denied_folder import no_new_files


class CreateFileBesideTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_a_new_empty_file_lies_in_the_folder_of_the_target(self):
        target = self.folder / "target.csv"
        paths = {Path(create_file_beside(str(target), ".new-")) for _ in range(5)}
        self.assertEqual(len(paths), 5)
        self.assertEqual(set(self.folder.iterdir()), paths)
        for path in paths:
            self.assertRegex(path.name, r"^\.new-[0-9a-f]{8}\.tmp$")
            self.assertEqual(path.read_bytes(), b"")

    def test_a_target_without_a_folder_belongs_to_the_working_folder(self):
        previous = os.getcwd()
        os.chdir(self.folder)
        try:
            path = create_file_beside("target.csv", ".new-")
        finally:
            os.chdir(previous)
        self.assertEqual(Path(path).parent.resolve(), self.folder.resolve())

    def test_a_folder_that_takes_no_new_files_is_refused_at_once(self):
        with no_new_files(self, self.folder), self.assertRaises(PermissionError):
            create_file_beside(str(self.folder / "target.csv"), ".new-")
        self.assertEqual(os.listdir(self.folder), [])


if __name__ == "__main__":
    unittest.main()
