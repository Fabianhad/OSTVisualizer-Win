import unittest

from ost_visualizer.domain.services.file_names import (
    bid_name_for_filename,
    page_name_for_filename,
    sanitize_filename,
)


class SanitizeFilenameTests(unittest.TestCase):
    def test_every_character_windows_forbids_becomes_an_underscore(self):
        self.assertEqual(sanitize_filename("Lot 1/2: Tower"), "Lot 1_2_ Tower")
        self.assertEqual(
            sanitize_filename('a\\b/c:d"e*f?g<h>i|j'), "a_b_c_d_e_f_g_h_i_j"
        )
        self.assertEqual(sanitize_filename("a\x00b\tc\nd\x1fe"), "a_b_c_d_e")

    def test_allowed_text_stays_the_same(self):
        for name in ("", "Bid", "caf\u00e9 (1), rev. 2 - A&B's [x]"):
            with self.subTest(name=name):
                self.assertEqual(sanitize_filename(name), name)


class BidNameForFilenameTests(unittest.TestCase):
    def test_a_bid_without_a_name_is_called_bid(self):
        for name in ("", " ", "\t\r\n"):
            with self.subTest(name=name):
                self.assertEqual(bid_name_for_filename(name), "Bid")

    def test_forbidden_characters_become_underscores(self):
        self.assertEqual(bid_name_for_filename("Lot 1/2: Tower"), "Lot 1_2_ Tower")

    def test_every_name_windows_reserves_gets_an_underscore(self):
        ports = [f"{port}{digit}" for port in ("COM", "LPT") for digit in "123456789"]
        superscripts = ["COM\u00b9", "COM\u00b2", "LPT\u00b3"]
        devices = ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
        for name in (*devices, *ports, *superscripts, "con", "Nul"):
            with self.subTest(name=name):
                self.assertEqual(bid_name_for_filename(name), f"{name}_")

    def test_a_reserved_name_before_a_dot_or_a_final_space_gets_an_underscore(self):
        for name, expected in (
            ("CON.v2", "CON_.v2"),
            ("com1.a.b", "com1_.a.b"),
            ("NUL ", "NUL_ "),
            ("AUX .1", "AUX_ .1"),
        ):
            with self.subTest(name=name):
                self.assertEqual(bid_name_for_filename(name), expected)

    def test_a_name_that_only_contains_a_reserved_word_stays_the_same(self):
        for name in ("Control", "CON 2", "My CON", "COM0", "COM10", "LPT", "v1.CON"):
            with self.subTest(name=name):
                self.assertEqual(bid_name_for_filename(name), name)


class PageNameForFilenameTests(unittest.TestCase):
    def test_a_page_without_a_name_is_called_page(self):
        for name in ("", " ", "\t\r\n"):
            with self.subTest(name=name):
                self.assertEqual(page_name_for_filename(name), "Page")

    def test_a_named_page_only_loses_forbidden_characters(self):
        for name, expected in (
            ("A1: Plan", "A1_ Plan"),
            ("NUL", "NUL"),
            (" A ", " A "),
        ):
            with self.subTest(name=name):
                self.assertEqual(page_name_for_filename(name), expected)


if __name__ == "__main__":
    unittest.main()
