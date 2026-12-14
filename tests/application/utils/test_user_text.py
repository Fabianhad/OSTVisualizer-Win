"""Which exception text may reach a person: a shared texts sentence (with its
placeholders filled), a known file or network cause, else the caller's own
sentence; developer guards and log texts never do."""

import unittest
import unittest.mock

from ost_visualizer.application.utils.user_text import (
    shared_user_text,
    user_error_message,
)
from ost_visualizer.shared.texts import (
    BID_OWNED_IDENTITY_MESSAGE_HAS_NO_ROW_FOR_UID_THE,
    FILE_ERROR_REASONS_MESSAGE_THE_FILE_IS_OPEN_IN_ANOTHER,
    OST_IMPORTER_LOG_SKIPPING_INVALID_TAKEOFF_S_DURING_OST,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE,
)

FALLBACK = "An unexpected error stopped the save."


class SharedUserTextTests(unittest.TestCase):
    def test_a_shared_sentence_is_user_text(self):
        error = RuntimeError(
            PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE
        )
        self.assertEqual(
            shared_user_text(error),
            PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE,
        )

    def test_a_filled_shared_template_is_user_text(self):
        message = BID_OWNED_IDENTITY_MESSAGE_HAS_NO_ROW_FOR_UID_THE.format(
            table="BidLayers", missing=99
        )
        self.assertEqual(shared_user_text(RuntimeError(message)), message)

    def test_developer_guards_log_texts_and_empty_text_are_not(self):
        self.assertIsNone(
            shared_user_text(
                ValueError("A queued layer deletion requires at least one layer")
            )
        )
        self.assertIsNone(
            shared_user_text(
                RuntimeError(
                    OST_IMPORTER_LOG_SKIPPING_INVALID_TAKEOFF_S_DURING_OST.format(
                        skipped_count=2, issues="x", descendant_diagnostic=""
                    )
                )
            )
        )
        self.assertIsNone(shared_user_text(RuntimeError("")))
        self.assertIsNone(shared_user_text(RuntimeError("   ")))

    def test_a_sentence_with_extra_text_is_not_user_text(self):
        message = PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE
        self.assertIsNone(shared_user_text(RuntimeError(message + " (driver detail)")))
        self.assertIsNone(shared_user_text(RuntimeError("detail: " + message)))


class UserErrorMessageTests(unittest.TestCase):
    def test_a_known_file_cause_comes_first(self):
        error = OSError(None, "in use", "x.mdb", 32)
        self.assertEqual(
            user_error_message(error, FALLBACK),
            FILE_ERROR_REASONS_MESSAGE_THE_FILE_IS_OPEN_IN_ANOTHER,
        )

    def test_shared_text_is_kept_and_anything_else_uses_the_fallback(self):
        shared = RuntimeError(
            PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE
        )
        self.assertEqual(
            user_error_message(shared, FALLBACK),
            PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE,
        )
        self.assertEqual(
            user_error_message(
                ValueError("SQL paste must use the collaboration queue"), FALLBACK
            ),
            FALLBACK,
        )
        self.assertEqual(user_error_message(OSError("odd"), FALLBACK), FALLBACK)


if __name__ == "__main__":
    unittest.main()


class SharedUserTextTemplateEdgeTests(unittest.TestCase):
    def test_an_empty_placeholder_still_matches_its_template(self):
        from ost_visualizer.shared.texts import (
            BID_OWNED_IDENTITY_MESSAGE_HAS_NO_ROW_FOR_UID_THE as template,
            OST_IMPORTER_LOG_SKIPPING_INVALID_TAKEOFF_S_DURING_OST as log_template,
        )

        filled = template.format(table="BidLayers", missing="")
        self.assertEqual(shared_user_text(RuntimeError(filled)), filled)
        # A log template filled with an empty part is still never user text.
        log_text = log_template.format(
            skipped_count=2, issues="x", descendant_diagnostic=""
        )
        self.assertIsNone(shared_user_text(RuntimeError(log_text)))

    def test_a_template_without_two_literal_words_never_matches(self):
        from ost_visualizer.application.utils import user_text

        with unittest.mock.patch.object(
            user_text._shared_texts,
            "ZZ_TEST_MESSAGE_ONLY_A_REASON",
            "{reason}.",
            create=True,
        ):
            user_text._shared_sentences.cache_clear()
            self.addCleanup(user_text._shared_sentences.cache_clear)
            self.assertIsNone(shared_user_text(RuntimeError("bad lock request.")))
