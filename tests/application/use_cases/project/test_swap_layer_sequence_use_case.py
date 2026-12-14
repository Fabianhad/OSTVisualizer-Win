import unittest
from unittest.mock import Mock

from ost_visualizer.application.use_cases.project.swap_layer_sequence_use_case import (
    SwapLayerSequenceUseCase,
)


class SwapLayerSequenceUseCaseTests(unittest.TestCase):
    def test_passes_the_bid_and_returns_the_writer_answer(self):
        for answer in (True, False):
            writer = Mock()
            writer.swap_layer_sequence.return_value = answer
            self.assertIs(
                SwapLayerSequenceUseCase(writer).execute(
                    "a.mdb", "10", "11", bid_uid="7"
                ),
                answer,
            )
            writer.swap_layer_sequence.assert_called_once_with(
                "a.mdb", "10", "11", bid_uid="7"
            )
        writer = Mock()
        SwapLayerSequenceUseCase(writer).execute("a.mdb", "10", "11")
        writer.swap_layer_sequence.assert_called_once_with(
            "a.mdb", "10", "11", bid_uid=None
        )


if __name__ == "__main__":
    unittest.main()
