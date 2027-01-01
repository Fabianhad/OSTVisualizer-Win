import unittest
from unittest.mock import patch

from ost_visualizer.presentation.utils.annotation_text_refusal import (
    refuse_unstorable_annotation_text,
    refuse_unstorable_notes,
    show_blank_annotation_text,
)

_WARNING = "ost_visualizer.presentation.utils.annotation_text_refusal.show_warning"


class TextRefusalTests(unittest.TestCase):
    def test_text_and_notes_name_the_first_character_that_cannot_be_stored(self):
        parent = object()
        for refuse, value, title, subject in (
            (
                refuse_unstorable_annotation_text,
                [("text", {"Text": "ok"}), ("callout", {"Text": "10 \u03a9 \u2265"})],
                "Annotation Text",
                "annotation text was",
            ),
            (refuse_unstorable_notes, "10 \u03a9 \u2265", "Notes", "notes were"),
        ):
            with self.subTest(title=title), patch(_WARNING) as warning:
                self.assertIs(refuse(parent, value), True)
                warning.assert_called_once_with(
                    parent,
                    title,
                    f"The {subject} not saved because this database cannot store the "
                    'character "\u03a9" (U+03A9). Remove or replace that character, '
                    "then try again.",
                )

    def test_text_that_can_be_stored_is_not_refused(self):
        with patch(_WARNING) as warning:
            self.assertIs(
                refuse_unstorable_annotation_text(None, [("text", {"Text": "5 €"})]),
                False,
            )
            for notes in ("", "Cost 5 € and “quoted”"):
                self.assertIs(refuse_unstorable_notes(None, notes), False)
        warning.assert_not_called()

    def test_blank_text_is_told_as_a_check_of_the_input(self):
        parent = object()
        with patch(_WARNING) as warning:
            show_blank_annotation_text(parent)
        warning.assert_called_once_with(
            parent,
            "Annotation Text",
            "Annotation text cannot be empty.",
            validation=True,
        )


if __name__ == "__main__":
    unittest.main()
