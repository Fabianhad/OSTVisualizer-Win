import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
    ReplacedEntryError,
)
from ost_visualizer.application.utils.user_text import user_error_message
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.services.undo_redo_service import UndoRedoService
from ost_visualizer.presentation.utils import uncertain_save
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER,
)


def _fail_the_commit():
    msg = "HY000"
    raise DatabaseCommitError(msg)


class RecoverUncertainSaveTests(unittest.TestCase):
    """A failed commit is told once and reloaded, whatever the views do with it."""

    MESSAGE = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
    NOT_READ_AGAIN = (
        " The data could not be read again, so what is shown may be out of date."
    )

    def setUp(self):
        self.reload = Mock(return_value=True)
        self.undo = UndoRedoService()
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

    def test_a_second_window_loses_the_redo_steps_of_any_bid(self):
        self.undo.set_active_bid(self.open_bid)
        self.undo.push_local(lambda: True, lambda: True)
        window = UndoRedoService()
        window.join_main_window(self.undo)
        window.set_active_bid(BidRef("c.mdb", "3"))
        window.push_local(lambda: True, lambda: True)
        window.undo()
        self.assertEqual((window.can_undo(), window.can_redo()), (False, True))
        self.recover("a.mdb")
        self.assertEqual(
            self.notices,
            [
                UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER
            ],
        )
        self.assertEqual((window.can_redo(), self.undo.can_undo()), (False, True))

    def test_a_second_window_that_waits_for_a_save_loses_its_place_in_the_list(self):
        window = UndoRedoService()
        window.join_main_window(self.undo)
        window.set_active_bid(self.open_bid)
        token = window.begin_forward_mutation(self.open_bid)
        self.recover("a.mdb")
        self.assertEqual(
            self.notices,
            [
                UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER
            ],
        )
        self.assertIs(window.is_forward_mutation_current(token), False)
        self.assertIs(window.undo_waits_for_save(), False)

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
        self.assertEqual(self.notices, [self.MESSAGE + self.NOT_READ_AGAIN])
        self.restore.assert_called_once_with()

    def test_a_dialog_knows_the_message_about_data_not_read_again(self):
        self.reload.return_value = False
        with self.assertRaises(RuntimeError) as raised:
            self.coordinator.save_for_dialog("a.mdb", _fail_the_commit)
        self.assertEqual(
            uncertain_save.save_failure_message(raised.exception, "failed"),
            self.MESSAGE + self.NOT_READ_AGAIN,
        )
        self.assertIs(uncertain_save.is_uncertain_save(raised.exception), True)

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
            _replaced_refusals=0,
            _uncertain_files=dict.fromkeys(("a.mdb", "c.mdb"), DatabaseCommitError()),
            save_uncertain=SimpleNamespace(
                emit=self.coordinator._on_delayed_save_uncertain
            ),
        )
        DeferredPersistenceManager._tell_uncertain_saves(saves)
        self.assertEqual(self.notices, [self.MESSAGE] * 2)
        self.notices.clear()
        saves._uncertain_files = {
            "a.mdb": ReplacedEntryError(),
            "c.mdb": DatabaseCommitError(),
        }
        DeferredPersistenceManager._tell_uncertain_saves(saves)
        self.assertEqual(
            self.notices,
            [
                (
                    "Your change was not saved, because the project or bid it belongs to "
                    "was renamed, deleted or replaced elsewhere. Check the list before you "
                    "continue."
                ),
                self.MESSAGE,
            ],
        )


class ReplacedMessageTests(unittest.TestCase):
    NOT_SAVED = (
        "Your change was not saved, because the project or bid it belongs to was "
        "renamed, deleted or replaced elsewhere."
    )

    def test_a_refused_change_says_which_undo_lists_were_cleared(self):
        for cleared, history in (
            (None, ""),
            ((False, False), ""),
            ((True, False), " The Undo history was cleared."),
            (
                (True, True),
                " The Undo history was cleared here and in other windows.",
            ),
            ((False, True), " The Undo history was cleared in other windows."),
        ):
            undo = cleared and SimpleNamespace(
                clear_after_uncertain_save=lambda _file, cleared=cleared: cleared
            )
            with (
                self.subTest(cleared=cleared),
                uncertain_save.recovering_from(ReplacedEntryError()),
            ):
                self.assertEqual(
                    uncertain_save.clear_history_after_uncertain_save("a.mdb", undo),
                    f"{self.NOT_SAVED}{history} Check the list before you continue.",
                )

    def test_a_save_during_the_recovery_does_not_change_its_message(self):
        with uncertain_save.recovering_from(ReplacedEntryError()):
            before = uncertain_save.unfinished_save_message()
            with uncertain_save.recovering_from(DatabaseCommitError()):
                self.assertNotEqual(uncertain_save.unfinished_save_message(), before)
            self.assertEqual(uncertain_save.unfinished_save_message(), before)
