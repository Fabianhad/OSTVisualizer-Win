import unittest

from ost_visualizer.domain.services.annotation_text_storage import (
    annotation_text_from_bytes,
    annotation_text_to_bytes,
    first_unstorable_annotation_character,
    first_unstorable_character_in_annotations,
)


class AnnotationTextBytesTests(unittest.TestCase):
    def test_text_uses_the_bytes_of_on_screen_takeoff(self):
        text = "Cost 5 € and “quoted” text\u2019s é"
        data = b"Cost 5 \x80 and \x93quoted\x94 text\x92s \xe9"
        self.assertEqual(annotation_text_to_bytes(text), data)
        self.assertEqual(annotation_text_from_bytes(data), text)

    def test_every_byte_survives_a_read_and_a_save(self):
        data = bytes(range(256))
        text = annotation_text_from_bytes(data)
        self.assertEqual(len(text), 256)
        self.assertEqual(annotation_text_to_bytes(text), data)
        self.assertIsNone(first_unstorable_annotation_character(text))

    def test_a_character_without_a_byte_is_not_replaced(self):
        for text in ("Ω", "\x80", "a\U0001f4cd"):
            with self.subTest(text=text), self.assertRaises(UnicodeEncodeError):
                annotation_text_to_bytes(text)


class FirstUnstorableAnnotationCharacterTests(unittest.TestCase):
    def test_windows_1252_text_and_empty_values_are_storable(self):
        for text in (
            "",
            None,
            "Café ° ÿ",
            "plain",
            "Cost 5 €",
            "“a” \u2018b\u2019 … ™",
        ):
            with self.subTest(text=text):
                self.assertIsNone(first_unstorable_annotation_character(text))

    def test_the_first_character_outside_windows_1252_is_named(self):
        cases = (
            ("Cost ≥ 5 €", "≥"),
            ("a\u03b1Ω", "\u03b1"),
            ("control \x80", "\x80"),
            ("pin \U0001f4cd", "\U0001f4cd"),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(first_unstorable_annotation_character(text), expected)

    def test_only_text_and_callout_annotations_are_checked(self):
        self.assertIsNone(
            first_unstorable_character_in_annotations(
                [("rect", {"Text": "Ω"}), ("namedview", {"Text": "Ω"})]
            )
        )
        self.assertEqual(
            first_unstorable_character_in_annotations(
                [("text", {"Text": "ok"}), ("callout", {"Text": "Ω"})]
            ),
            "Ω",
        )
        self.assertEqual(
            first_unstorable_character_in_annotations(
                [("rect", {"Text": "≥"}), ("text", {"Text": "Ω"})]
            ),
            "Ω",
        )


if __name__ == "__main__":
    unittest.main()
