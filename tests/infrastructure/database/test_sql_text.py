import unittest

from ost_visualizer.infrastructure.database.sql_text import bracketed
from tests.helpers.raised import Raised


class BracketedTests(unittest.TestCase):
    def test_a_schema_identifier_is_wrapped_in_brackets(self):
        for name, expected in (
            ("BidTakeoffs", "[BidTakeoffs]"),
            ("UID", "[UID]"),
            ("Paste Errors", "[Paste Errors]"),
            ("MSysObjects", "[MSysObjects]"),
        ):
            with self.subTest(name=name):
                self.assertEqual(bracketed(name), expected)

    def test_a_name_that_could_end_the_brackets_early_is_refused(self):
        for name in (
            "",
            "]",
            "Bids]; DROP TABLE [Bids",
            "Bids]",
            "Bid\nTakeoffs",
            "Bid\x00Takeoffs",
            "Bid\tTakeoffs",
        ):
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as raised:
                    bracketed(name)
                self.assertEqual(
                    raised.exception,
                    Raised(ValueError, f"Refusing an unsafe SQL identifier: {name!r}"),
                )


if __name__ == "__main__":
    unittest.main()
