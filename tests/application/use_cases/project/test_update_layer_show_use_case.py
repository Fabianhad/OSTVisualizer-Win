import unittest
from unittest.mock import Mock, create_autospec

from ost_visualizer.application.interfaces.i_project_write_port import (
    IProjectWritePort,
)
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

    def test_default_layers_get_the_requested_state_and_return_the_writer_answer(self):
        for show, answer in ((True, True), (False, True), (True, False)):
            with self.subTest(show=show, answer=answer):
                writer = create_autospec(
                    IProjectWritePort, instance=True, spec_set=True
                )
                writer.update_default_layer_show.return_value = answer
                self.assertIs(
                    UpdateLayerShowUseCase(writer).execute_default("a.mdb", "10", show),
                    answer,
                )
                writer.update_default_layer_show.assert_called_once_with(
                    "a.mdb", "10", show
                )
                self.assertEqual(len(writer.mock_calls), 1)


if __name__ == "__main__":
    unittest.main()
