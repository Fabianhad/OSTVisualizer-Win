from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.builders import component_builder
from ost_visualizer.presentation.components.toolbar_overflow import (
    SettingsOverflowWidget,
)
from ost_visualizer.presentation.managers.ui_access_manager import (
    Feature,
    UIAccessManager,
)
from tests.integration.master_data.test_unreadable_bid_data import (
    HIDDEN_LAYERS_UNREAD,
    PanelsOfABidTestCase,
)
from tests.integration.master_data.test_unreadable_lists import FILE
from tests.presentation.dialogs.master_data_support import FakeIconProvider
from tests.presentation.managers.permission_support import _License
from tests.presentation.managers.surface_access_support import _Capabilities

AREAS_OFF = (
    "The areas could not be read. Drawing, pasting takeoffs and assigning areas are "
    "switched off. Open the bid again to read the areas again."
)
NEEDS_AREAS = (Feature.PLACE_PLAN_ITEMS, Feature.ASSIGN_AREA)
STAYS_ON = (Feature.EDIT_PLAN_ITEMS, Feature.EDIT_PAGE_SETTINGS)


class AreasOfAnOpenBidTests(PanelsOfABidTestCase):
    """The area box and the commands that write an area, over an Access file."""

    def build_coordinator(self):
        super().build_coordinator()
        coordinator = self.coordinator
        ui_state = coordinator.ui_state_manager
        ui_state.selected_file_path = FILE
        ui_state.selected_project_uid = None
        ui_state.selected_area_uid = ""
        ui_state.place_condition_uid = None
        ui_state.is_database_selected = lambda: True
        access = UIAccessManager(
            self.bus,
            _License(),
            SimpleNamespace(is_ost_active=lambda: False),
            self.data,
            ui_state,
            _Capabilities(),
        )
        self.addCleanup(access.cleanup)
        coordinator.ui_access_manager = access
        coordinator._undo_service = None
        coordinator.plan_view = None
        coordinator._refresh_takeoff_dependent_page_controls = Mock()
        coordinator._is_summary_tab_active = lambda: False
        parts = MagicMock()
        parts.project_read_service = self.reads
        parts.project_write_service = coordinator._project_write_service
        parts.project_data_service = self.data
        parts.ui_access_manager = access
        parts.viewer_container = self.host
        self.host.icon_provider = FakeIconProvider()
        with patch.multiple(
            component_builder,
            add_overflow_widget=Mock(),
            PlanViewActionHandler=Mock(),
            UndoRedoService=Mock(),
        ):
            component_builder.ComponentBuilder(self.host)._build_settings_bar(parts)
        self.bar = coordinator._settings_bar = parts.settings_bar
        self.overflow = SettingsOverflowWidget(self.bar, self.host)
        self.access = access

    def open_bid(self, bid_uid="7"):
        self.coordinator._takeoff_workspace_bid_ref = None
        warnings = super().open_bid(bid_uid)
        self.bar.load_page("1", 1.0, 1.0, "1")
        self.bar.set_interactive(True)
        return warnings

    def assert_switched(self, *, on, text):
        for combo in (self.bar.area_combo, self.overflow.area_combo):
            self.assertIs(combo.isEnabled(), on)
        self.assertEqual(self.bar.area_combo.currentText(), text)
        self.assertIs(self.bar.area_browse_btn.isEnabled(), on)
        self.assertTrue(self.bar.scale_combo.isEnabled())
        for feature in NEEDS_AREAS:
            self.assertIs(self.access.is_allowed(feature), on, feature)
        for feature in STAYS_ON:
            self.assertTrue(self.access.is_allowed(feature), feature)

    def assert_off(self):
        self.assert_switched(on=False, text="(Areas not read)")
        self.assertEqual(self.bar.area_combo._area_items, {})
        self.assertEqual(self.overflow.area_combo.placeholderText(), "(Areas not read)")

    def assert_on(self):
        self.assert_switched(on=True, text="Stored")

    def areas_changed(self):
        self.coordinator._on_remote_areas_changed(database_id=FILE, bid_uid="7")

    def test_a_bid_with_readable_areas_opens_with_everything_switched_on(self):
        self.assertEqual(self.open_bid(), [])
        self.assert_on()

    def test_a_bid_without_any_area_can_be_drawn_on(self):
        self.database.execute("DELETE FROM BidAreas")
        self.assertEqual(self.open_bid(), [])
        self.assert_switched(on=True, text="(All Areas)")

    def test_unreadable_areas_are_told_once_and_switch_off_what_needs_them(self):
        with self.failing("BidAreas"):
            self.assertEqual(self.open_bid(), [("Open Bid", AREAS_OFF)])
            self.assert_off()
            self.assertEqual(self.open_bid(), [])
            self.assert_off()
        self.assertEqual(self.messages, [])

    def test_areas_that_become_unreadable_while_the_bid_opens(self):
        read = self.reads.read_bid_areas
        with patch.object(self.reads, "read_bid_areas", return_value=None):
            self.assertEqual(self.open_bid(), [("Open Bid", AREAS_OFF)])
        self.assert_off()
        self.assertIsNotNone(read(FILE, "7"))

    def test_opening_the_bid_again_switches_everything_on_again(self):
        with self.failing("BidAreas"):
            self.open_bid()
        self.assertEqual(self.open_bid(), [])
        self.assert_on()

    def test_an_area_can_be_chosen_again_once_the_areas_are_read(self):
        with self.failing("BidAreas"):
            self.open_bid()
        self.open_bid()
        chosen = []
        self.bar.area_change_requested.connect(lambda *change: chosen.append(change))
        box = self.bar.area_combo
        box._on_tree_clicked(box._area_items["1"].index())
        self.assertEqual(chosen, [(FILE, "1", "1")])

    def test_the_bid_before_leaves_neither_its_areas_nor_its_block(self):
        self.open_bid("7")
        with self.failing("BidAreas"):
            self.assertEqual(self.open_bid("8"), [("Open Bid", AREAS_OFF)])
            self.assert_off()
        self.assertEqual(self.open_bid("7"), [])
        self.assert_on()

    def test_a_closed_bid_leaves_no_notice_in_the_area_box(self):
        with self.failing("BidAreas"):
            self.open_bid()
        self.assert_off()
        self.coordinator._reset_takeoff_workspace_state()
        self.assertEqual(self.bar.area_combo.currentText(), "")
        self.assertEqual(self.overflow.area_combo.placeholderText(), "")

    def test_areas_that_are_unreadable_at_a_later_reload_are_told(self):
        self.assertEqual(self.open_bid(), [])
        with self.failing("BidAreas"):
            self.assertEqual(self.open_bid(), [("Open Bid", AREAS_OFF)])
        self.assert_off()

    def test_a_second_unreadable_list_is_told_with_the_areas(self):
        with self.failing("BidAreas"):
            self.open_bid()
            with self.layers_unreadable_after_the_bid():
                self.assertEqual(
                    self.open_bid(),
                    [("Open Bid", f"{HIDDEN_LAYERS_UNREAD}\n{AREAS_OFF}")],
                )

    def test_a_live_change_reads_the_areas_again(self):
        self.coordinator.ui_state_manager.active_page_uid = "1"
        with self.failing("BidAreas"):
            self.open_bid()
            self.areas_changed()
            self.assert_off()
        with patch.object(self.data, "get_page_area_selections", lambda: {"1": "1"}):
            self.areas_changed()
        self.assert_on()

    def test_drawing_ends_when_the_areas_become_unreadable(self):
        self.open_bid()
        seen = []
        self.access.subscribe_access_state_changed(
            lambda: seen.append(self.access.is_allowed(Feature.PLACE_PLAN_ITEMS))
        )
        with patch.object(self.reads, "read_bid_areas", return_value=None):
            self.open_bid()
        self.assertEqual(seen, [False])
        self.open_bid()
        self.assertEqual(seen, [False, True])

    def test_another_bid_is_not_touched_by_a_late_answer(self):
        self.open_bid("7")
        self.data.record_bid_areas_read(BidRef(FILE, "8"), None)
        self.assertFalse(self.data.are_bid_areas_unread())
