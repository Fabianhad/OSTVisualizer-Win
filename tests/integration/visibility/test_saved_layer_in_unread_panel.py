import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ost_visualizer.application.services.project_write_service import WriteReloadResult
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.layer import BidLayer, with_saved_layer
from ost_visualizer.presentation.components.layers_sidebar import BidLayersSidebar
from ost_visualizer.presentation.coordinators import ui_event_coordinator
from ost_visualizer.presentation.coordinators.sidebar_coordinator import (
    SidebarCoordinator,
)
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from tests.domain.services.test_project_data_service import _real_service
from tests.helpers.uncertain_save import RecordedSaves
from tests.presentation.dialogs.master_data_support import _app

BID = BidRef("a.mdb", "7")
OTHER_BID = BidRef("a.mdb", "8")
SHARED = ("1", "Image", 1)
WALLS = ("10", "Walls", 2)
LATER = ("11", "Later", 3)
DOORS = ("12", "Doors", 3)
NOT_REFRESHED = (
    "Refresh Error",
    (
        "The layer was created and is shown in the list, but the rest of the list "
        "could not be refreshed."
    ),
)


class SavedLayerOrderTests(unittest.TestCase):
    """The same rows move down as in the database."""

    ROWS = (
        BidLayer("1", "", "Shared", True, 3, is_template=True, is_locked=True),
        BidLayer("2", "7", "Own copy", True, 4, is_template=True, is_locked=True),
        BidLayer("3", "7", "Before", True, 2),
        BidLayer("4", "7", "At", True, 3),
        BidLayer("5", "8", "Another bid", True, 5),
    )

    def order(self, saved):
        layers = with_saved_layer(list(self.ROWS), saved)
        self.assertEqual([layer.sequence for layer in self.ROWS], [3, 4, 2, 3, 5])
        return [(layer.uid, layer.sequence) for layer in layers]

    def test_a_bid_layer_moves_the_layers_of_its_bid(self):
        self.assertEqual(
            self.order(BidLayer("9", "7", "New", True, 3)),
            [("3", 2), ("1", 3), ("9", 3), ("4", 4), ("2", 5), ("5", 5)],
        )

    def test_a_default_layer_moves_the_default_layers(self):
        self.assertEqual(
            self.order(BidLayer("9", "", "New", True, 3, is_template=True)),
            [("3", 2), ("4", 3), ("9", 3), ("1", 4), ("2", 5), ("5", 5)],
        )


class SavedLayerInUnreadPanelTests(unittest.TestCase):
    """A layer that is saved while the layers cannot be read again is listed."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        self.data, self.model = _real_service(current_bid_ref=BID)
        self.selected = BID
        self.owner = object()
        self.data.get_bid = lambda _ref: self.owner
        self.stored = self.layers()
        ui_state = SimpleNamespace(get_selected_bid_ref=lambda: self.selected)
        self.reads = SimpleNamespace(
            read_bid_layers=lambda _file, _bid: self.stored,
            get_layer_uids_in_use=lambda _file, _bid: set(),
        )
        self.sidebars = SidebarCoordinator(self.reads, ui_state, self.data)
        self.panel = BidLayersSidebar(None)
        self.addCleanup(self.panel.deleteLater)
        self.sidebars.bid_layers_sidebar = self.panel
        self.sidebars.load_bid_layers_sidebar()
        self.panel.set_interactive(True)
        self.saved = Mock(name="insert_layer_result")
        self.saved.return_value = WriteReloadResult(
            "11", write_success=True, reload_success=False
        )
        self.queued = []
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator._is_cleaning_up = False
        coordinator._status_panel = None
        coordinator.main_window = None
        coordinator.project_data = self.data
        coordinator.ui_state_manager = ui_state
        coordinator.ui_access_manager = SimpleNamespace(
            is_allowed=lambda _feature: True, is_bid_locked=lambda: False
        )
        coordinator._sidebar = self.sidebars
        coordinator._flush_deferred_for_file = lambda _file: True
        self.recovery = RecordedSaves()
        coordinator.recover_uncertain_save = self.recovery.recover_uncertain_save
        coordinator.present_queued_mutation_error = Mock(name="present_error")
        self.sql = False
        coordinator._project_write_service = SimpleNamespace(
            uses_sql_collaboration_mutations=lambda _file: self.sql,
            insert_layer_result=self.saved,
            queue_layer_insert=lambda *args: self.queued.append(args),
        )
        self.coordinator = coordinator
        self.panel.layer_added.connect(coordinator._on_layer_added)
        shown = patch.object(ui_event_coordinator, "show_warning")
        self.warning = shown.start()
        self.addCleanup(shown.stop)

    @staticmethod
    def layers(*added):
        return [
            BidLayer("1", "", "Image", True, 1, is_template=True, is_locked=True),
            BidLayer("10", "7", "Walls", True, 2),
            *(BidLayer(uid, "7", name, True, order) for uid, name, order in added),
        ]

    def listed(self):
        self.assertEqual(self.data.get_bid_layer_snapshot(), self.panel.get_layers())
        return [(la.uid, la.name, la.sequence) for la in self.panel.get_layers()]

    def add(self, name, after="10"):
        self.panel.set_pending_selection(after)
        self.panel._on_add_clicked()
        item = self.panel._pending_new_item
        with patch.object(ui_event_coordinator.logger, "warning"):
            item.setText(1, name)
        if self.panel._pending_new_item is not None:
            self.panel._remove_pending_new_layer()

    def test_the_saved_layer_is_listed_selected_and_not_added_twice(self):
        self.add("Later")
        self.assertEqual(self.listed(), [SHARED, WALLS, LATER])
        self.assertEqual(self.panel._selected_uid, "11")
        self.assertTrue(self.panel.get_layer_visibility("11"))
        self.assertEqual(self.warning.call_args.args, (None, *NOT_REFRESHED))
        with patch(
            "ost_visualizer.presentation.components.layers_sidebar.show_warning"
        ) as refused:
            self.add(" LATER ")
        refused.assert_called_once()
        self.saved.assert_called_once_with("a.mdb", "7", "Later", 2)
        self.assertEqual(self.listed(), [SHARED, WALLS, LATER])

    def test_the_message_comes_when_the_layer_is_in_the_list(self):
        seen = []
        self.warning.side_effect = lambda *_args: seen.append(self.listed())
        self.add("Later")
        self.assertEqual(seen, [[SHARED, WALLS, LATER]])

    def test_the_layers_after_it_move_down_like_the_stored_ones(self):
        self.stored = self.layers(DOORS)
        self.sidebars.load_bid_layers_sidebar()
        self.add("Later")
        self.assertEqual(self.listed(), [SHARED, WALLS, LATER, ("12", "Doors", 4)])

    def test_a_later_read_replaces_the_shown_layer(self):
        for case, added, expected in (
            ("still stored", [LATER], [SHARED, WALLS, LATER]),
            ("deleted elsewhere", [], [SHARED, WALLS]),
        ):
            with self.subTest(case):
                self.stored = self.layers()
                self.sidebars.load_bid_layers_sidebar()
                self.add("Later")
                self.stored = self.layers(*added)
                self.sidebars.load_bid_layers_sidebar()
                self.assertEqual(self.listed(), expected)

    def test_a_layer_that_is_not_certain_to_be_saved_is_not_listed(self):
        self.saved.side_effect = DatabaseCommitError
        with patch.object(self.coordinator, "_tell_refused_access_save") as refused:
            self.add("Later")
        self.assertEqual(self.listed(), [SHARED, WALLS])
        self.assertEqual(self.recovery.reloads, ["a.mdb"])
        self.warning.assert_not_called()
        refused.assert_not_called()

    def test_a_layer_that_was_read_again_is_not_listed_twice(self):
        def saved_and_read(*_args):
            self.stored = self.layers(LATER)
            self.sidebars.load_bid_layers_sidebar()
            return WriteReloadResult("11", write_success=True, reload_success=False)

        self.saved.side_effect = saved_and_read
        self.add("Later")
        self.assertEqual(self.listed(), [SHARED, WALLS, LATER])

    def test_only_the_open_bid_gets_the_layer(self):
        for selected, loaded in ((OTHER_BID, BID), (BID, OTHER_BID)):
            with self.subTest(selected=selected, loaded=loaded):
                self.selected = selected
                self.model.current_bid_ref = loaded
                self.coordinator.show_saved_layer(BID, "11", "Later", 2)
                self.assertEqual(self.listed(), [SHARED, WALLS])

    def test_a_panel_without_its_layers_stays_empty(self):
        self.model.bid_layers_unread = True
        self.coordinator.show_saved_layer(BID, "11", "Later", 2)
        self.assertEqual(self.panel.get_layers(), [])
        self.assertTrue(self.data.are_bid_layers_unread())

    def complete(self, status, created=("11",)):
        self.sql = True
        self.add("Later")
        completed = self.queued[-1][4]
        with patch.object(ui_event_coordinator.logger, "warning"):
            completed(
                QueuedMutationResult(
                    database_id="a.mdb",
                    runtime_generation=1,
                    operation_id="00000000-0000-4000-8000-000000000001",
                    outcome_status=status,
                    created_resource_ids=created,
                    commit_attempted=True,
                )
            )

    def test_a_shared_database_lists_a_layer_that_is_surely_stored(self):
        self.complete(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED)
        self.assertEqual(self.listed(), [SHARED, WALLS, LATER])
        self.data.replace_remote_bid_families(
            BID, SimpleNamespace(bid_layers=self.layers(LATER)), {"layers"}
        )
        self.sidebars.load_bid_layers_sidebar_from_memory()
        self.assertEqual(self.listed(), [SHARED, WALLS, LATER])
        self.data.replace_remote_bid_families(
            BID, SimpleNamespace(bid_layers=self.layers()), {"layers"}
        )
        self.sidebars.load_bid_layers_sidebar_from_memory()
        self.assertEqual(self.listed(), [SHARED, WALLS])

    def test_a_shared_database_does_not_list_what_is_not_surely_stored(self):
        for status, created in (
            (MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN, ("11",)),
            (MutationOutcomeStatus.CONFLICT, ("11",)),
            (MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED, ()),
        ):
            with self.subTest(status=status, created=created):
                self.complete(status, created)
                self.assertEqual(self.listed(), [SHARED, WALLS])

    def test_a_shared_database_does_not_list_it_in_another_bid(self):
        self.sql = True
        self.add("Later")
        self.selected = OTHER_BID
        with patch.object(self.coordinator, "project_data", Mock()) as data:
            data.get_bid.return_value = self.owner
            self.queued[-1][4](
                SimpleNamespace(
                    outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                    created_resource_ids=("11",),
                    rejection_reason=None,
                    message="",
                )
            )
            data.add_saved_layer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
