import unittest

from ost_visualizer.application.dtos.import_result import ImportResult, ImportStatus


class ImportResultTests(unittest.TestCase):
    def test_only_success_is_true(self):
        for status in ImportStatus:
            with self.subTest(status=status):
                self.assertIs(
                    bool(ImportResult(status)), status is ImportStatus.SUCCESS
                )

    def test_the_message_defaults_to_empty(self):
        self.assertEqual(ImportResult(ImportStatus.UNEXPECTED).message, "")
        self.assertEqual(
            ImportResult(ImportStatus.NO_BID, "No bid.").message, "No bid."
        )


if __name__ == "__main__":
    unittest.main()
