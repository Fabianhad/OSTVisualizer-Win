import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helpers import native_build


class RequireCurrentBuildTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.binary = self.root / "ost_pdf.pyd"
        self.binary.write_bytes(b"")
        os.utime(self.binary, (2000, 2000))
        for source in native_build.SOURCES["ost_pdf"]:
            self._write_source(source, 1000)
        self.module = SimpleNamespace(
            __name__="package.pdf.ost_pdf", __file__=str(self.binary)
        )

    def _write_source(self, source, modified):
        path = self.root / source
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"")
        os.utime(path, (modified, modified))

    def test_a_binary_newer_than_every_source_is_accepted(self):
        native_build.require_current_build(self.module, self.root)

    def test_one_newer_source_fails_and_names_the_source_and_the_rebuild(self):
        for source in native_build.SOURCES["ost_pdf"]:
            with self.subTest(source=source):
                self._write_source(source, 3000)
                with self.assertRaises(AssertionError) as raised:
                    native_build.require_current_build(self.module, self.root)
                self._write_source(source, 1000)
                self.assertIn(f"({source})", str(raised.exception))
                self.assertIn("--target ost_pdf", str(raised.exception))

    def test_every_listed_source_exists(self):
        for sources in native_build.SOURCES.values():
            for source in sources:
                with self.subTest(source=source):
                    self.assertTrue((native_build.SOURCE_ROOT / source).is_file())
