import time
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

    def test_a_name_cut_at_the_limit_does_not_end_in_a_blank(self):
        cut = "L" * (PAGE_NAME_MAX_LENGTH - 1)
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", f"{cut} tail", 1, 1, EXTRACTED), cut
        )
        self.assertEqual(
            imported_page_name(f"C:/P/{cut} tail.pdf", "", 1, 1, FILE_NAME), cut
        )

    def test_control_characters_are_removed_and_line_breaks_become_one_space(self):
        for label, expected in (
            ("S\x00-1\x07", "S-1"),
            ("S-1\x7f\x9f", "S-1"),
            ("S-1\r\nFloor plan", "S-1 Floor plan"),
            ("S-1 \t Floor plan", "S-1 Floor plan"),
            ("S-1\x1f\x85Roof", "S-1 Roof"),
            ("S-1\x0bRoof", "S-1 Roof"),
            ("S-1\x0cRoof", "S-1 Roof"),
            ("S-1\x1cRoof", "S-1 Roof"),
            ("S-1\x85Roof", "S-1 Roof"),
            ("S-1 \x00", "S-1"),
            ("\x00S-1", "S-1"),
            ("S-1  Roof", "S-1  Roof"),
        ):
            with self.subTest(label=label):
                self.assertEqual(
                    imported_page_name("C:/P/A.pdf", label, 1, 1, EXTRACTED), expected
                )

    def test_a_very_long_blank_label_is_cleaned_without_a_long_wait(self):
        blanks = " " * 100_000
        started = time.perf_counter()
        for label, expected in (
            (blanks, "A.pdf"),
            (f"S-1{blanks}\nRoof", "S-1 Roof"),
            (f"S-1\n{blanks}Roof", "S-1 Roof"),
            ("\n " * 50_000, "A.pdf"),
        ):
            with self.subTest(length=len(label), expected=expected):
                self.assertEqual(
                    imported_page_name("C:/P/A.pdf", label, 1, 1, EXTRACTED), expected
                )
        self.assertLess(time.perf_counter() - started, 5.0)

    def test_a_label_of_control_characters_only_falls_back_to_the_file_name(self):
        self.assertEqual(
            imported_page_name("C:/P/A.pdf", "\x00\x01 \x02", 2, 3, EXTRACTED),
            "A.pdf (2)",
        )

    def test_control_characters_of_the_file_name_are_removed_in_both_modes(self):
        path = "C:/P/A\x7f1\x80.pdf"
        self.assertEqual(imported_page_name(path, "", 1, 1, EXTRACTED), "A1.pdf")
        self.assertEqual(imported_page_name(path, "", 2, 2, FILE_NAME), "A1 (2)")
        self.assertEqual(
            imported_page_name("C:/P/\x7f.pdf", "", 1, 1, FILE_NAME), ".pdf"
        )

    def test_equal_names_are_left_equal(self):
        self.assertEqual(
            [
                imported_page_name("C:/P/A.pdf", label, number, 2, EXTRACTED)
                for number, label in ((1, "S-1"), (2, "S-1 "))
            ],
            ["S-1", "S-1"],
        )

    def test_a_file_name_without_a_stem_keeps_the_whole_name(self):
        self.assertEqual(imported_page_name("C:/P/.pdf", "", 1, 1, FILE_NAME), ".pdf")
        self.assertEqual(
            imported_page_name("C:/P/   .pdf", "", 1, 1, FILE_NAME), "   .pdf"
        )


if __name__ == "__main__":
    unittest.main()
