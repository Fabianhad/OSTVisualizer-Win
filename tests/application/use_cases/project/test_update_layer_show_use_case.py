import unittest
from unittest.mock import Mock

from ost_visualizer.application.use_cases.project.update_layer_show_use_case import (
    UpdateLayerShowUseCase,
)


class UpdateLayerShowUseCaseTests(unittest.TestCase):
    def test_passes_the_bid_and_returns_the_writer_answer(self):
        for answer in (True, False):
            writer = Mock()
            writer.update_layer_show.return_value = answer
            self.assertIs(
                UpdateLayerShowUseCase(writer).execute(
                    "a.mdb", "10", True, bid_uid="7"
                ),
                answer,
            )
            writer.update_layer_show.assert_called_once_with(
                "a.mdb", "10", True, bid_uid="7"
            )
        writer = Mock()
        UpdateLayerShowUseCase(writer).execute("a.mdb", "10", False)
        writer.update_layer_show.assert_called_once_with(
            "a.mdb", "10", False, bid_uid=None
        )


if __name__ == "__main__":
    unittest.main()
