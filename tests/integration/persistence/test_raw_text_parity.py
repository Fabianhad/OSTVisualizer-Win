import unittest

import tests.helpers.mdb.schema_support as access
from ost_visualizer.infrastructure.parsers.ost_serializer import (
    serialize_row,
)
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter


class CrossSystemRawTextWorkflowTests(unittest.TestCase):
    def test_raw_export_import_mapping_uses_storage_encoding_on_both_backends(self):
        for table, column, content, encoding in (
            ("BidTexts", "Name", "café / Ã©\n  end ", "cp1252"),
            ("BidCallOuts", "Name", "Entrée €", "cp1252"),
            # Curly quotes are bytes 0x93/0x94 in cp1252 and do not exist in
            # latin-1, so this pins the exact single-byte codec.
            ("BidTexts", "Name", "q“x”", "cp1252"),
            ("Bids", "Notes", "Entrée €", "cp1252"),
            ("BidConditions", "Notes", "Entrée €", "cp1252"),
            ("BidZones", "Notes", "Entrée €", "cp1252"),
            ("BidComments", "Comment", "Entrée €", "cp1252"),
            ("BidLaborCostCodes", "Notes", "Résumé / 東京", "utf-8"),
            ("CostCodes", "Description", "Résumé / 東京", "utf-8"),
            ("BidConditionFolders", "Description", "Résumé / 東京", "utf-8"),
            ("BidPageFolders", "Description", "Résumé / 東京", "utf-8"),
            ("BidProjects", "Description", "Résumé / 東京", "utf-8"),
            ("BidNotes", "Notes", "Résumé / 東京", "utf-8"),
            ("BidPlanRooms", "Documents", "Résumé / 東京", "utf-8"),
        ):
            with self.subTest(table=table):
                stored = content.encode(encoding)
                raw = serialize_row((stored,), [(column, bytes)], table=table)[column]
                self.assertEqual(raw, content)
                mdb = access.MdbWriter.__new__(access.MdbWriter)
                sql = SqlProjectWriter.__new__(SqlProjectWriter)
                self.assertEqual(
                    mdb._convert_access_value(
                        raw, "longbinary", table=table, column=column
                    ),
                    stored,
                )
                self.assertEqual(
                    sql._convert_sql_import_value(
                        raw, "varbinary", table=table, column=column
                    ),
                    stored,
                )
