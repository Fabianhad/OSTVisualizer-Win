import unittest

from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.page import PAGE_NAME_MAX_LENGTH
from ost_visualizer.domain.services.imported_page_names import imported_page_name

EXTRACTED = Config.PDF_PAGE_NAMING_EXTRACTED
FILE_NAME = Config.PDF_PAGE_NAMING_FILE_NAME


class ImportedPageNameTests(unittest.TestCase):
    def test_extracted_mode_keeps_todays_names(self):
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", "S-101", 1, 2, EXTRACTED), "S-101"
        )
        self.assertEqual(imported_page_name("C:/P/A.pdf", "", 1, 1, EXTRACTED), "A.pdf")
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", "", 2, 3, EXTRACTED), "A.pdf (2)"
        )
        self.assertEqual(imported_page_name("C:/P/B.png", "", 1, 1, EXTRACTED), "B.png")

    def test_file_name_mode_uses_the_name_without_extension(self):
        self.assertEqual(
            imported_page_name("C:/P/A101.pdf", "S-101", 1, 1, FILE_NAME), "A101"
        )
        self.assertEqual(
            imported_page_name("C:/P/A101.pdf", "S-101", 1, 2, FILE_NAME), "A101 (1)"
        )
        self.assertEqual(
            imported_page_name("C:/P/A101.pdf", "", 2, 2, FILE_NAME), "A101 (2)"
        )
        self.assertEqual(
            imported_page_name("C:/P/v1.2 plan.pdf", "", 1, 1, FILE_NAME), "v1.2 plan"
        )

    def test_an_unknown_mode_is_the_extracted_mode(self):
        self.assertEqual(imported_page_name("C:/P/A.pdf", "S-1", 1, 1, "other"), "S-1")

    def test_a_blank_label_falls_back_to_the_file_name(self):
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", "   ", 1, 1, EXTRACTED), "A.pdf"
        )
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", "  S-1 \t", 1, 1, EXTRACTED), "S-1"
        )

    def test_unicode_names_are_kept(self):
        self.assertEqual(
            imported_page_name("C:/P/Ébauche \u2013 niveau 2.pdf", "", 1, 1, FILE_NAME),
            "Ébauche \u2013 niveau 2",
        )
        self.assertEqual(
            imported_page_name("C:/P/x.pdf", "平面図 1", 1, 1, EXTRACTED), "平面図 1"
        )

    def test_a_name_never_exceeds_the_page_name_limit_and_keeps_its_number(self):
        long_label = "L" * 300
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", long_label, 1, 1, EXTRACTED),
            "L" * PAGE_NAME_MAX_LENGTH,
        )
        stem = "F" * 254
        name = imported_page_name(f"C:/P/{stem}.pdf", "", 12, 20, FILE_NAME)
        self.assertEqual(len(name), PAGE_NAME_MAX_LENGTH)
        self.assertTrue(name.endswith(" (12)"))

    def test_a_file_name_without_a_stem_keeps_the_whole_name(self):
        self.assertEqual(imported_page_name("C:/P/.pdf", "", 1, 1, FILE_NAME), ".pdf")
        self.assertEqual(
            imported_page_name("C:/P/   .pdf", "", 1, 1, FILE_NAME), "   .pdf"
        )


if __name__ == "__main__":
    unittest.main()
