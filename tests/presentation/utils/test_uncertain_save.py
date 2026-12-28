import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ost_visualizer.application.utils.user_text import user_error_message
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.utils import uncertain_save
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)


def _fail_the_commit():
    msg = "HY000"
    raise DatabaseCommitError(msg)


class RecoverUncertainSaveTests(unittest.TestCase):
    """A failed commit is told once and reloaded, whatever the views do with it."""

    MESSAGE = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE

    def setUp(self):
        self.reload = Mock(return_value=True)
        self.undo = Mock()
        self.restore = Mock()
        self.notices = []
        self.open_bid = BidRef("b.mdb", "1")
        self.coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        self.coordinator._is_cleaning_up = False
        self.coordinator._plan_view_handler = SimpleNamespace(
            recover_uncertain_save=self.recover
        )

    def recover(self, database_id, *, show=None):
        uncertain_save.recover_uncertain_save(
            database_id,
            data_service=SimpleNamespace(get_current_bid_ref=lambda: self.open_bid),
            undo_service=self.undo,
            write_service=SimpleNamespace(reload_and_notify=self.reload),
            show=show or self.notices.append,
            restore=self.restore,
        )

    def test_a_save_without_an_open_bid_is_told_and_reloaded(self):
        self.open_bid = None
        self.recover("a.mdb")
        self.assertEqual(self.notices, [self.MESSAGE])
        self.reload.assert_called_once_with("a.mdb")
        self.undo.clear.assert_not_called()

    def test_a_view_that_raises_leaves_the_message_and_the_reloaded_data(self):
        self.reload.side_effect = KeyError("Tower A")
        with self.assertLogs(uncertain_save.logger, "WARNING") as logged:
            self.recover("a.mdb")
        self.assertEqual(self.notices, [self.MESSAGE])
        self.restore.assert_not_called()
        self.assertIn("KeyError", logged.output[0])
        self.assertNotIn("Tower A", "".join(logged.output))

    def test_data_that_could_not_be_read_again_are_put_back(self):
        self.reload.return_value = False
        self.recover("a.mdb")
        self.assertEqual(self.notices, [self.MESSAGE])
        self.restore.assert_called_once_with()

    def test_a_window_gets_the_message_when_a_view_raises(self):
        self.reload.side_effect = KeyError("a view")
        with self.assertRaises(Exception) as raised:
            self.coordinator.save_for_dialog("a.mdb", _fail_the_commit)
        self.assertEqual(user_error_message(raised.exception, "failed"), self.MESSAGE)

    def test_a_plan_edit_is_told_once_when_a_view_raises(self):
        self.reload.side_effect = KeyError("a view")
        self.assertIs(
            self.coordinator.save_or_reload("a.mdb", _fail_the_commit, uncertain=True),
            True,
        )
        self.assertEqual(self.notices, [self.MESSAGE])

    def test_delayed_saves_of_two_files_are_both_told_when_a_view_raises(self):
        self.reload.side_effect = KeyError("a view")
        saves = SimpleNamespace(
            _uncertain_files=["a.mdb", "c.mdb"],
            save_uncertain=SimpleNamespace(
                emit=self.coordinator._on_delayed_save_uncertain
            ),
        )
        DeferredPersistenceManager._tell_uncertain_saves(saves)
        self.assertEqual(self.notices, [self.MESSAGE] * 2)
