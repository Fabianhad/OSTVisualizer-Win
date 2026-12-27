import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tests.integration.mdb.text_style_support as access
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment

_NOTE = "Cost 5 € and “quoted” text\u2019s"
_NOTE_BYTES = b"Cost 5 \x80 and \x93quoted\x94 text\x92s"
_UNASSIGNED_BYTES = b"a\x81b\x8dc\x8fd\x90e\x9d"
_READ_NAMES = {
    "BidTexts": "SELECT [Name] FROM [BidTexts]",
    "BidCallOuts": "SELECT [Name] FROM [BidCallOuts]",
}
_WRITE_NAMES = (
    "UPDATE [BidTexts] SET [Name]=?",
    "UPDATE [BidCallOuts] SET [Name]=?",
)


@skips.requires_access
class AnnotationTextCharactersAccessTests(unittest.TestCase):
    """Notes are stored in the bytes On-Screen Takeoff uses (Windows-1252)."""

    def _run_in_child(self):
        # Access has a process-wide client-task ceiling, so the databases are
        # opened in a process of their own.
        if os.environ.get("OSTV_NOTE_CHARACTERS_ACCESS_CHILD") == "1":
            return True
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "faulthandler",
                "-m",
                "unittest",
                "tests." + self.id().removeprefix("tests."),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            env=isolated_child_environment(self, OSTV_NOTE_CHARACTERS_ACCESS_CHILD="1"),
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return False

    def _stored(self, path):
        connection = access.pyodbc.connect(
            f"DRIVER={{{access._ACCESS_DRIVER}}};DBQ={path};", autocommit=True
        )
        try:
            cursor = connection.cursor()
            return {
                table: [bytes(row[0]) for row in cursor.execute(statement)]
                for table, statement in _READ_NAMES.items()
            }
        finally:
            connection.close()

    def _store(self, path, data):
        connection = access.pyodbc.connect(
            f"DRIVER={{{access._ACCESS_DRIVER}}};DBQ={path};", autocommit=True
        )
        try:
            for statement in _WRITE_NAMES:
                connection.cursor().execute(statement, data)
        finally:
            connection.close()

    def test_a_note_keeps_every_character_through_save_export_and_import(self):
        if not self._run_in_child():
            return
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            source = str(Path(directory) / "notes.mdb")
            target = str(Path(directory) / "imported.mdb")
            for path in (source, target):
                self.assertTrue(
                    access.DatabaseCreator().create_database(Path(path), "Notes")
                )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            bid = writer.create_bid(
                source,
                None,
                {
                    "job_name": "Notes",
                    "pages": [
                        {
                            "name": "Page",
                            "width": 42.0,
                            "height": 30.0,
                            "scale_factor1": 1.0,
                            "scale_factor2": 1.0,
                        }
                    ],
                },
            )
            (page,) = reader.get_bid_data(source, bid)[3]

            def notes(path, bid_uid):
                connections.close_database(path)
                return {
                    item.annotation_type: item
                    for item in reader.get_bid_data(path, bid_uid)[6]
                }

            def texts(path, bid_uid):
                return {
                    kind: item.properties["Text"]
                    for kind, item in notes(path, bid_uid).items()
                }

            inserted = writer.insert_annotations(
                source,
                bid,
                [
                    access.InsertAnnotationSpec(
                        page_uid=page,
                        annotation_type=kind,
                        position=position,
                        color="#123456",
                        width=1,
                        properties={"Text": _NOTE},
                    )
                    for kind, position in (
                        ("text", [1.0, 2.0, 80.0, 24.0, 0.0]),
                        ("callout", [1.0, 2.0, 80.0, 24.0, 5.0, 6.0]),
                    )
                ],
            )
            self.assertEqual(len(inserted), 2)
            both = {"text": _NOTE, "callout": _NOTE}
            self.assertEqual(texts(source, bid), both)
            connections.close_database(source)
            self.assertEqual(
                self._stored(source),
                {"BidTexts": [_NOTE_BYTES], "BidCallOuts": [_NOTE_BYTES]},
            )

            ost = str(Path(directory) / "notes.ost")
            exported = OstExporter(uom_service).export(
                reader.get_raw_bid_data(source, bid), ost
            )
            self.assertTrue(exported.success, exported.error_message)
            self.assertEqual(Path(ost).read_text(encoding="utf-8").count(_NOTE), 2)
            self.assertTrue(OstImporter(writer).import_ost(ost, target))
            hierarchy, _ = reader.parse_file(target)
            imported = next(b.uid for b in hierarchy.orphan_bids if b.name == "Notes")
            self.assertEqual(texts(target, imported), both)
            connections.close_database(target)
            self.assertEqual(
                self._stored(target),
                {"BidTexts": [_NOTE_BYTES], "BidCallOuts": [_NOTE_BYTES]},
            )

            # Bytes Windows-1252 leaves unassigned survive a read and a save.
            self._store(source, _UNASSIGNED_BYTES)
            read = notes(source, bid)
            self.assertTrue(
                writer.save_annotation_text_properties(
                    source,
                    [
                        (item.uid, kind, dict(item.properties))
                        for kind, item in read.items()
                    ],
                )
            )
            connections.close_database(source)
            self.assertEqual(
                self._stored(source),
                {
                    "BidTexts": [_UNASSIGNED_BYTES],
                    "BidCallOuts": [_UNASSIGNED_BYTES],
                },
            )
            connections.close()


if __name__ == "__main__":
    unittest.main()
