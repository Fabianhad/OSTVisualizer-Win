import importlib
import os
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock, call, patch

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.components.settings_bar import (
    SettingsBar,
    SettingsBarAreaCallbacks,
)
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.texts import (
    AREA_COMBO_LABEL_AREAS_NOT_READ,
    SCALE_TOOLTIP,
    SETTINGS_BAR_CHOICE_CUSTOM_SCALE,
    SETTINGS_BAR_LABEL_AREA,
    SETTINGS_BAR_MESSAGE_THE_AREAS_WERE_SAVED_BUT_COULD,
    SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
    SETTINGS_BAR_TITLE_BID_AREAS,
    SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE,
    SETTINGS_BAR_TOOLTIP_AREA,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterSettingsBar as _master_data_support_MasterSettingsBar,
    _app as _master_data_support__app,
)


def _area_callbacks(load, **callbacks) -> SettingsBarAreaCallbacks:
    return SettingsBarAreaCallbacks(
        load_areas_fn=load, load_areas_to_edit_fn=load, **callbacks
    )


def _destroyed_area_picker() -> AssertionError:
    return AssertionError("destroyed area picker must not be read")


class PageAreaContinuationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_area_return_requires_current_editable_page(self):
        for transition in (
            "current",
            "navigate",
            "clear",
            "access",
            "disabled",
            "replacement",
            "unprojected_replacement",
            "close",
            "same_page_projection",
            "area_projection_replaced",
            "selected_area_missing",
        ):
            for accepted in (False, True):
                with self.subTest(transition=transition, accepted=accepted):
                    access = Mock()
                    access.is_allowed.return_value = True
                    areas = [
                        BidArea("a", "bid", "", "A", 0),
                        BidArea("b", "bid", "", "B", 1),
                    ]
                    pages = {"page": SimpleNamespace(uid="page")}
                    load = Mock(side_effect=lambda *_args, areas=areas: list(areas))
                    bar = SettingsBar(
                        Mock(),
                        Mock(),
                        Mock(),
                        access,
                        make_workspace_state_model(),
                        get_page_fn=pages.get,
                        area_callbacks=_area_callbacks(
                            load=load, save_areas_fn=lambda *args, **kwargs: {}
                        ),
                    )
                    bar.load_bid_areas(BidRef("db", "bid"))
                    bar.load_page("page", 1, 1, "a")
                    bar.set_interactive(True)
                    changes = Mock()
                    bar.area_change_requested.connect(changes)

                    def execute(
                        child,
                        bus,
                        *,
                        accepted=accepted,
                        access=access,
                        areas=areas,
                        bar=bar,
                        load=load,
                        pages=pages,
                        transition=transition,
                    ):
                        if transition == "close":
                            bar.close()
                        elif transition == "unprojected_replacement":
                            pages["page"] = SimpleNamespace(uid="page")
                        elif transition == "same_page_projection":
                            bar.load_page("page", 1, 1, "a")
                        elif transition == "area_projection_replaced":
                            bar.load_bid_areas(BidRef("db", "bid"), areas=areas)
                        elif transition == "replacement":
                            pages["page"] = SimpleNamespace(uid="page")
                            bar.load_page("page", 2, 3, "b")
                        elif transition == "navigate":
                            bar.load_page("other", 1, 1, "b")
                        elif transition == "clear":
                            bar.clear_page()
                        elif transition == "access":
                            access.is_allowed.return_value = False
                        elif transition == "disabled":
                            bar.set_interactive(False)
                        if transition != "clear":
                            bar.area_combo.set_current_area_uid("b")
                        if accepted:
                            child._selected_uid = (
                                "missing"
                                if transition == "selected_area_missing"
                                else "a"
                            )
                        load.reset_mock()
                        return (
                            QtWidgets.QDialog.DialogCode.Accepted
                            if accepted
                            else QtWidgets.QDialog.DialogCode.Rejected
                        )

                    try:
                        with patch(
                            "ost_visualizer.presentation.components.settings_bar.exec_with_ost_blocking",
                            execute,
                        ):
                            bar._on_area_browse()
                        self.assertEqual(
                            load.call_count,
                            (
                                1
                                if transition
                                in (
                                    "current",
                                    "same_page_projection",
                                    "selected_area_missing",
                                )
                                else 0
                            ),
                        )
                        if transition not in (
                            "current",
                            "same_page_projection",
                            "clear",
                        ):
                            self.assertEqual(bar.get_current_area_uid(), "b")
                        if transition not in ("current", "same_page_projection"):
                            changes.assert_not_called()
                        elif accepted:
                            self.assertEqual(bar.get_current_area_uid(), "a")
                            self.assertEqual(
                                changes.call_args_list, [call("db", "page", "a")]
                            )
                        else:
                            self.assertEqual(bar.get_current_area_uid(), "b")
                            changes.assert_not_called()
                    finally:
                        delete(bar)
                        QtCore.QCoreApplication.sendPostedEvents(
                            None, QtCore.QEvent.Type.DeferredDelete
                        )


class SettingsBarScaleDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        self.bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            refresh_areas_fn=lambda _file_path: None,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )

    def tearDown(self):
        self.bar.deleteLater()
        self.app.processEvents()

    def test_custom_scale_display_tracks_page_refresh_without_emitting_requests(self):
        scale_requests = []
        custom_requests = []
        self.bar.scale_change_requested.connect(
            lambda *args: scale_requests.append(args)
        )
        self.bar.custom_scale_requested.connect(
            lambda *args: custom_requests.append(args)
        )
        index_changes = []
        self.bar.scale_combo.currentIndexChanged.connect(index_changes.append)
        initial_count = self.bar.scale_combo.count()
        for _ in range(12):
            self.bar.load_page("custom-1", 0.26, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentText(), '0.26" = 1\' 0"')
        self.assertEqual(self.bar.scale_combo.count(), initial_count)
        self.assertEqual(scale_requests, [])
        self.assertEqual(custom_requests, [])
        self.assertEqual(index_changes, [])
        self.bar.load_page("custom-2", 0.3751, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentText(), '0.3751" = 1\' 0"')
        self.assertEqual(self.bar.scale_combo.count(), initial_count)
        self.bar.load_page("custom-1", 0.26000000000000001, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentText(), '0.26" = 1\' 0"')
        self.assertEqual(self.bar.scale_combo.count(), initial_count)

    def test_switching_between_custom_and_predefined_resets_one_custom_item(self):
        custom_index = self.bar.scale_combo.count() - 1
        initial_count = self.bar.scale_combo.count()
        self.bar.load_page("custom", 0.26, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentIndex(), custom_index)
        self.assertEqual(self.bar.scale_combo.itemText(custom_index), '0.26" = 1\' 0"')
        self.bar.load_page("predefined", 0.125, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentText(), '1/8" = 1\' 0"')
        self.assertEqual(
            self.bar.scale_combo.itemText(custom_index),
            SETTINGS_BAR_CHOICE_CUSTOM_SCALE,
        )
        self.bar.load_page("custom", 0.26, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentIndex(), custom_index)
        self.assertEqual(self.bar.scale_combo.count(), initial_count)

    def test_predefined_and_reloaded_scale_labels_remain_readable(self):
        for sf1, sf2, expected in (
            (1.0, 240.0, '1" = 20\' 0"'),
            (0.125, 12.0, '1/8" = 1\' 0"'),
            (0.1875, 12.0, '3/16" = 1\' 0"'),
        ):
            self.bar.load_page("page", sf1, sf2, "")
            self.assertEqual(self.bar.scale_combo.currentText(), expected)
        self.bar.load_page("custom", 0.26, 12.0, "")
        self.bar.scale_combo.blockSignals(True)
        self.bar.clear_bid()
        self.assertTrue(self.bar.scale_combo.signalsBlocked())
        self.assertEqual(
            self.bar.scale_combo.itemText(self.bar.scale_combo.count() - 1),
            SETTINGS_BAR_CHOICE_CUSTOM_SCALE,
        )
        self.assertEqual(self.bar.scale_combo.currentIndex(), -1)
        self.bar.scale_combo.blockSignals(False)
        self.bar.load_page("custom", 0.26, 12.0, "")
        self.assertEqual(self.bar.scale_combo.currentText(), '0.26" = 1\' 0"')

    def test_the_first_scale_of_the_list_is_shown_as_itself(self):
        combo = self.bar.scale_combo
        label = combo.itemText(0)
        self.bar.load_page("page", *combo.itemData(0), "")
        self.assertEqual((combo.currentIndex(), combo.currentText()), (0, label))

    def test_programmatic_area_updates_preserve_existing_qt_signal_block(self):
        self.bar.area_combo.blockSignals(True)
        try:
            self.bar.load_bid_areas(
                BidRef("db.mdb", "bid-1"),
                areas=[BidArea("area-1", "bid-1", "", "Area 1", 0)],
            )
            self.assertTrue(self.bar.area_combo.signalsBlocked())
            self.bar.load_page("page-1", 1.0, 1.0, "area-1")
            self.assertTrue(self.bar.area_combo.signalsBlocked())
            self.bar.clear_bid()
            self.assertTrue(self.bar.area_combo.signalsBlocked())
        finally:
            self.bar.area_combo.blockSignals(False)
        self.bar.load_bid_areas(
            BidRef("db.mdb", "bid-1"),
            areas=[BidArea("area-1", "bid-1", "", "Area 1", 0)],
        )
        self.bar.load_page("page-1", 1.0, 1.0, "area-1")
        self.bar.clear_bid()
        self.assertFalse(self.bar.area_combo.signalsBlocked())
        self.assertFalse(self.bar.scale_combo.signalsBlocked())

    def test_area_usage_is_owned_and_cleared_with_bid_state(self):
        bid_usage = {"area-1"}
        page_usage = {"area-1"}
        self.bar.load_bid_areas(
            BidRef("db.mdb", "bid-1"),
            areas=[BidArea("area-1", "bid-1", "", "Area 1", 0)],
            areas_with_takeoff=bid_usage,
        )
        self.bar.load_page(
            "page-1",
            1.0,
            1.0,
            "area-1",
            areas_with_takeoff=page_usage,
        )
        bid_usage.clear()
        page_usage.clear()
        self.assertEqual(self.bar._bid_areas_in_use, {"area-1"})
        self.assertEqual(self.bar._page_areas_in_use, {"area-1"})
        self.bar.clear_bid()
        self.assertIsNone(self.bar._bid_areas_in_use)
        self.assertIsNone(self.bar._page_areas_in_use)
        self.assertEqual(self.bar._current_scale_index, -1)

    def test_clear_page_removes_stale_controls_but_retains_loaded_bid(self):
        bid_ref = BidRef("db.mdb", "bid-1")
        self.bar.load_bid_areas(
            bid_ref,
            areas=[BidArea("area-1", "bid-1", "", "Area 1", 0)],
        )
        self.bar.load_page("page-1", 1.0, 1.0, "area-1")
        self.bar.set_interactive(True)
        self.bar.clear_page()
        self.assertEqual(self.bar._bid_ref, bid_ref)
        self.assertIn("area-1", self.bar.area_combo._area_items)
        self.assertIsNone(self.bar._page_uid)
        self.assertEqual(self.bar.scale_combo.currentIndex(), -1)
        self.assertEqual(self.bar.area_combo.get_current_area_uid(), "")
        self.assertFalse(self.bar.scale_combo.isEnabled())
        self.assertFalse(self.bar.area_combo.isEnabled())
        self.assertFalse(self.bar.area_browse_btn.isEnabled())

    def test_the_large_detail_and_site_scales_are_offered_shown_and_requested(self):
        requests = []
        self.bar.scale_change_requested.connect(lambda *args: requests.append(args))
        self.bar.load_bid_areas(BidRef("db.mdb", "bid-1"), areas=[])
        self.bar.set_interactive(True)
        combo = self.bar.scale_combo
        for ratio, label in (
            ((6.0, 12.0), '6" = 1\' 0"'),
            ((12.0, 12.0), '12" = 1\' 0"'),
            ((1.0, 2400.0), '1" = 200\' 0"'),
        ):
            with self.subTest(label):
                self.bar.load_page("page", *ratio, None)
                self.assertEqual(combo.currentText(), label)
                self.assertEqual(combo.currentData(), ratio)
                self.assertLess(combo.currentIndex(), combo.count() - 1)
                self.bar.load_page("page", 0.26, 12.0, None)
                requests.clear()
                index = combo.findText(label)
                combo.setCurrentIndex(index)
                combo.activated.emit(index)
                self.assertEqual(requests, [("db.mdb", "page", *ratio)])

    def test_non_architectural_custom_and_invalid_scales_use_safe_display(self):
        self.bar.load_page("metric-custom", 2.5, 1000.0, "")
        self.assertEqual(self.bar.scale_combo.currentText(), "2.5 : 1000")
        for sf1, sf2 in (
            (None, 12.0),
            (0.0, 12.0),
            (0.26, 0.0),
            (-0.26, 12.0),
            (0.26, -12.0),
            (float("nan"), 12.0),
            (0.26, float("inf")),
            ("not-a-number", 12.0),
        ):
            with self.subTest(sf1=sf1, sf2=sf2):
                self.bar.load_page("invalid", sf1, sf2, "")
                self.assertEqual(self.bar.scale_combo.currentIndex(), -1)
                self.assertEqual(self.bar.scale_combo.currentText(), "")
                self.assertEqual(self.bar._current_scale_index, -1)
                self.assertEqual(
                    self.bar.scale_combo.itemText(self.bar.scale_combo.count() - 1),
                    SETTINGS_BAR_CHOICE_CUSTOM_SCALE,
                )


class SettingsBarControlStateTests(unittest.TestCase):
    def setUp(self):
        self.app = _master_data_support__app()
        self.stored = [BidArea("area-1", "bid-1", "", "Area 1", 0)]
        self.bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            refresh_areas_fn=lambda *_args: [],
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda _uid: None,
            area_callbacks=_area_callbacks(load=lambda *_args: self.stored),
        )
        self.addCleanup(self.bar.deleteLater)
        self.bid_ref = BidRef("db.mdb", "bid-1")

    def _usable(self):
        bar = self.bar
        return tuple(
            control.isEnabled()
            for control in (bar.scale_combo, bar.area_combo, bar.area_browse_btn)
        )

    def _bold(self):
        return {uid for uid, item in self._items().items() if item.font().bold()}

    def _items(self):
        return self.bar.area_combo._area_items

    def test_the_bar_shows_the_scale_list_and_the_named_area_list(self):
        bar = self.bar
        layout = bar.layout()
        placed = [layout.itemAt(index).widget() for index in range(layout.count())]
        scale, label, area, browse = [widget for widget in placed if widget]
        self.assertEqual(
            (scale, area, browse),
            (bar.scale_combo, bar.area_combo, bar.area_browse_btn),
        )
        self.assertEqual(label.text(), SETTINGS_BAR_LABEL_AREA)
        self.assertEqual(browse.text(), "...")
        self.assertEqual(scale.toolTip(), SCALE_TOOLTIP)
        self.assertEqual(area.toolTip(), SETTINGS_BAR_TOOLTIP_AREA)
        self.assertEqual((scale.width(), area.width()), (120, 120))

    def test_a_new_bar_cannot_be_used_before_editing_is_allowed(self):
        self.bar.load_bid_areas(self.bid_ref)
        self.bar.load_page("page", 1.0, 1.0, None)
        self.assertEqual(self._usable(), (False, False, False))

    def test_the_controls_can_be_used_only_on_an_editable_page(self):
        bar = self.bar
        self.assertEqual(self._usable(), (False, False, False))
        self.assertEqual(bar.scale_combo.currentIndex(), -1)
        bar.set_interactive(True)
        self.assertEqual(self._usable(), (False, False, False))
        bar.load_page("page", 1.0, 1.0, None)
        self.assertEqual(self._usable(), (True, True, False))
        bar.load_bid_areas(self.bid_ref)
        self.assertEqual(self._usable(), (True, True, True))
        bar.set_interactive(False)
        self.assertEqual(self._usable(), (False, False, False))
        bar.load_page("page", 1.0, 1.0, None)
        bar.load_bid_areas(self.bid_ref)
        self.assertEqual(self._usable(), (False, False, False))
        bar.set_interactive(True)
        self.assertEqual(self._usable(), (True, True, True))
        bar.clear_page()
        bar.load_bid_areas(self.bid_ref)
        self.assertEqual(self._usable(), (False, False, False))

    def test_areas_that_cannot_be_read_are_named_and_cannot_be_chosen(self):
        bar = self.bar
        bar.set_interactive(True)
        bar.load_bid_areas(self.bid_ref)
        bar.load_page("page", 1.0, 1.0, "area-1")
        stored, self.stored = self.stored, None
        bar.load_bid_areas(self.bid_ref)
        self.assertEqual(bar.area_combo.currentText(), AREA_COMBO_LABEL_AREAS_NOT_READ)
        self.assertTrue(bar.is_unread)
        self.assertEqual(self._usable(), (True, False, False))
        bar.load_page("page", 1.0, 1.0, "area-1")
        self.assertEqual(self._usable(), (True, False, False))
        self.stored = stored
        bar.load_bid_areas(self.bid_ref, selected_uid="area-1")
        self.assertEqual(bar.area_combo.currentText(), "Area 1")
        self.assertFalse(bar.is_unread)
        self.assertEqual(self._usable(), (True, True, True))
        self.stored = None
        bar.load_bid_areas(self.bid_ref)
        bar.clear_bid()
        self.assertFalse(bar.is_unread)
        self.assertEqual(self._items(), {})
        self.stored = stored
        bar.load_bid_areas(self.bid_ref)
        self.assertIn("area-1", self._items())
        bar.clear_bid()
        self.assertEqual(self._items(), {})

    def test_areas_with_takeoffs_are_bold(self):
        bar = self.bar
        self.stored.append(BidArea("area-2", "bid-1", "", "Area 2", 1))
        bar.load_bid_areas(self.bid_ref, areas_with_takeoff={"area-1"})
        self.assertEqual(self._bold(), {"area-1"})
        bar.load_page("page", 1.0, 1.0, None, areas_with_takeoff={"area-2"})
        self.assertEqual(self._bold(), {"area-2"})
        bar.update_area_usage({"area-1", "area-2"})
        self.assertEqual(self._bold(), {"area-2"})
        bar.update_area_usage(None, {"area-1"})
        self.assertEqual(self._bold(), {"area-1"})
        bar.clear_page()
        self.assertEqual(self._bold(), set())

    def test_every_new_state_is_announced(self):
        bar = self.bar
        announced = Mock()
        bar.presentation_state_changed.connect(announced)

        def unread():
            self.stored = None
            bar.load_bid_areas(self.bid_ref)

        for name, change in (
            ("areas", lambda: bar.load_bid_areas(self.bid_ref)),
            ("page", lambda: bar.load_page("page", 1.0, 1.0, None)),
            ("use", lambda: bar.update_bold_states({"area-1"})),
            ("interactive", lambda: bar.set_interactive(True)),
            ("no page", bar.clear_page),
            ("no bid", bar.clear_bid),
            ("unread", unread),
        ):
            with self.subTest(change=name):
                announced.reset_mock()
                change()
                announced.assert_called_once_with()

    def test_the_popup_sizes_are_restored_per_list_and_announced(self):
        bar = self.bar
        sizes = {"main_scale": [410, 420], "main_area": [430, 440]}
        bar.set_dropdown_popup_sizes(sizes)
        self.assertEqual(bar.get_dropdown_popup_sizes(), sizes)
        bar.set_dropdown_popup_sizes({})
        self.assertEqual(bar.get_dropdown_popup_sizes(), sizes)
        for combo in (bar.scale_combo, bar.area_combo):
            announced = Mock()
            bar.dropdown_size_changed.connect(announced)
            combo.popup_size_changed.emit()
            announced.assert_called_once_with()
            bar.dropdown_size_changed.disconnect(announced)

    def test_a_vertical_bar_stacks_narrower_controls(self):
        bar = self.bar
        controls = (bar.scale_combo, bar.area_combo, bar.area_browse_btn)
        for orientation, vertical in (
            (QtCore.Qt.Orientation.Horizontal, False),
            (QtCore.Qt.Orientation.Vertical, True),
            (QtCore.Qt.Orientation.Horizontal, False),
        ):
            with self.subTest(orientation=orientation):
                bar.set_orientation(orientation)
                bar.resize(bar.sizeHint())
                bar.layout().activate()
                places = [control.geometry().topLeft() for control in controls]
                order = [place.y() if vertical else place.x() for place in places]
                self.assertEqual(order, sorted(set(order)))
                for combo in controls[:2]:
                    self.assertEqual(combo.width(), 80 if vertical else 120)

    def test_the_custom_entry_returns_to_the_scale_chosen_last(self):
        bar = self.bar
        bar.load_bid_areas(self.bid_ref)
        bar.load_page("page", 1.0, 1.0, None)
        bar.set_interactive(True)
        combo = bar.scale_combo
        chosen = combo.findText('1/8" = 1\' 0"')
        for index in (chosen, combo.count() - 1):
            combo.setCurrentIndex(index)
            combo.activated.emit(index)
        self.assertEqual(combo.currentIndex(), chosen)

    def test_a_scale_can_be_chosen_after_the_custom_entry(self):
        bar = self.bar
        bar.load_bid_areas(self.bid_ref)
        bar.load_page("page", 1.0, 1.0, None)
        bar.set_interactive(True)
        requests = Mock()
        bar.scale_change_requested.connect(requests)
        combo = bar.scale_combo
        chosen = combo.findText('1/8" = 1\' 0"')
        for index in (combo.count() - 1, chosen):
            combo.activated.emit(index)
        requests.assert_called_once_with("db.mdb", "page", 0.125, 12.0)

    def test_no_entry_of_the_scale_list_requests_nothing(self):
        bar = self.bar
        bar.load_bid_areas(self.bid_ref)
        bar.load_page("page", 1.0, 1.0, None)
        bar.set_interactive(True)
        requests = Mock()
        bar.scale_change_requested.connect(requests)
        bar.custom_scale_requested.connect(requests)
        bar._on_scale_activated(-1)
        requests.assert_not_called()

    def test_an_area_can_be_chosen_after_unread_areas_are_read_again(self):
        bar = self.bar
        requests = Mock()
        bar.area_change_requested.connect(requests)
        stored, self.stored = self.stored, None
        bar.load_bid_areas(self.bid_ref)
        self.stored = stored
        bar.load_bid_areas(self.bid_ref)
        bar.load_page("page", 1.0, 1.0, None)
        bar.set_interactive(True)
        bar.area_combo._on_tree_clicked(self._items()["area-1"].index())
        requests.assert_called_once_with("db.mdb", "page", "area-1")

    def test_new_takeoffs_go_to_no_area_when_all_areas_are_shown(self):
        bar = self.bar
        bar.load_bid_areas(self.bid_ref)
        for chosen, takeoff_area in (("", "0"), ("area-1", "area-1")):
            bar.load_page("page", 1.0, 1.0, chosen)
            self.assertEqual(bar.get_selected_area_uid(), chosen)
            self.assertEqual(bar.get_current_area_uid(), takeoff_area)


class MasterDataDialogButtonModeTests(unittest.TestCase):
    def test_page_settings_scale_activation_emits_one_request_per_commit(self):
        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            refresh_areas_fn=lambda _file_path: None,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"), areas=[])
        bar.load_page("page-1", 1.0, 1.0, "")
        bar.set_interactive(True)
        scale_requests = []
        custom_requests = []
        bar.scale_change_requested.connect(
            lambda *args: scale_requests.append(tuple(args))
        )
        bar.custom_scale_requested.connect(
            lambda *args: custom_requests.append(tuple(args))
        )
        try:
            predefined_index = next(
                index
                for index in range(bar.scale_combo.count())
                if isinstance(bar.scale_combo.itemData(index), tuple)
                and bar.scale_combo.itemData(index) != (1.0, 1.0)
            )
            expected_scale = bar.scale_combo.itemData(predefined_index)
            bar.scale_combo.activated.emit(predefined_index)
            bar.scale_combo.activated.emit(predefined_index)
            custom_index = bar.scale_combo.count() - 1
            bar.scale_combo.activated.emit(custom_index)
            self.assertEqual(
                scale_requests,
                [
                    ("db.mdb", "page-1", *expected_scale),
                    ("db.mdb", "page-1", *expected_scale),
                ],
            )
            self.assertEqual(custom_requests, [("db.mdb", "page-1")])
        finally:
            bar.deleteLater()

    def test_page_settings_custom_scale_activation_restores_previous_scale(self):
        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            refresh_areas_fn=lambda _file_path: None,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"), areas=[])
        bar.load_page("page-1", 0.125, 12.0, "")
        bar.set_interactive(True)
        scale_requests = []
        custom_requests = []
        bar.scale_change_requested.connect(
            lambda *args: scale_requests.append(tuple(args))
        )
        bar.custom_scale_requested.connect(
            lambda *args: custom_requests.append(tuple(args))
        )
        try:
            custom_index = bar.scale_combo.count() - 1
            previous_index = bar.scale_combo.currentIndex()
            self.assertEqual(bar.scale_combo.currentText(), '1/8" = 1\' 0"')
            bar.scale_combo.setCurrentIndex(custom_index)
            bar.scale_combo.activated.emit(custom_index)
            self.assertEqual(bar.scale_combo.currentIndex(), previous_index)
            self.assertEqual(custom_requests, [("db.mdb", "page-1")])
            self.assertEqual(scale_requests, [])
        finally:
            bar.deleteLater()

    def test_page_settings_scale_and_area_activation_are_ignored_when_not_editable(
        self,
    ):
        for blocker in ("access", "not_interactive", "no_page", "no_bid"):
            with self.subTest(blocker=blocker):
                allowed = {"value": blocker != "access"}
                bar = _master_data_support_MasterSettingsBar(
                    _master_data_support_FakeIconProvider(),
                    event_bus=EventBus(),
                    refresh_areas_fn=lambda _file_path: None,
                    ui_access_manager=SimpleNamespace(
                        is_allowed=lambda _feature, *, allowed=allowed: allowed["value"]
                    ),
                    get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
                )
                scale_requests = []
                custom_requests = []
                area_requests = []
                bar.scale_change_requested.connect(
                    lambda *args, scale_requests=scale_requests: scale_requests.append(
                        tuple(args)
                    )
                )
                bar.custom_scale_requested.connect(
                    lambda *args, custom_requests=custom_requests: (
                        custom_requests.append(tuple(args))
                    )
                )
                bar.area_change_requested.connect(
                    lambda *args, area_requests=area_requests: area_requests.append(
                        tuple(args)
                    )
                )
                try:
                    if blocker != "no_bid":
                        bar.load_bid_areas(
                            BidRef("db.mdb", "bid-1"),
                            areas=[BidArea("area-1", "bid-1", "", "Area 1", 0)],
                        )
                    if blocker != "no_page":
                        bar.load_page("page-1", 1.0, 1.0, "")
                    bar.set_interactive(blocker != "not_interactive")
                    custom_index = bar.scale_combo.count() - 1
                    bar.scale_combo.activated.emit(0)
                    bar.scale_combo.activated.emit(custom_index)
                    bar.area_combo.area_activated.emit("area-1")
                    self.assertEqual(scale_requests, [])
                    self.assertEqual(custom_requests, [])
                    self.assertEqual(area_requests, [])
                    allowed["value"] = True
                    if blocker == "access":
                        bar.load_bid_areas(
                            BidRef("db.mdb", "bid-1"),
                            areas=[BidArea("area-1", "bid-1", "", "Area 1", 0)],
                        )
                        bar.load_page("page-1", 1.0, 1.0, "")
                        bar.set_interactive(True)
                        bar.area_combo.area_activated.emit("area-1")
                        self.assertEqual(
                            area_requests, [("db.mdb", "page-1", "area-1")]
                        )
                finally:
                    bar.deleteLater()

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        warning = patch(f"{SettingsBar.__module__}.show_warning")
        self.warning = warning.start()
        self.addCleanup(warning.stop)

    def tearDown(self):
        self.app.processEvents()

    def test_page_settings_area_picker_saves_without_database_refresh(self):
        load_calls = []
        save_calls = []
        refresh_calls = []
        workspace_models = []
        area_events = []
        event_bus = EventBus()
        event_bus.subscribe(
            AppEvents.REMOTE_AREAS_CHANGED, lambda **event: area_events.append(event)
        )

        def load_areas(file_path, bid_uid):
            load_calls.append((file_path, bid_uid))
            if not refresh_calls:
                return []
            return [BidArea("area-2", "bid-1", "", "Area 2", 1)]

        def save_areas(
            file_path,
            bid_uid,
            changes,
            publish_database_refreshed_after_write=True,
        ):
            save_calls.append(
                (
                    file_path,
                    bid_uid,
                    changes,
                    {
                        "publish_database_refreshed_after_write": (
                            publish_database_refreshed_after_write
                        )
                    },
                )
            )
            return {"new_0": "area-2"}

        def refresh_areas(file_path, bid_uid, deleted_uids):
            refresh_calls.append((file_path, bid_uid, deleted_uids))
            return [BidArea("area-2", "bid-1", "", "Area 2", 1)]

        class CapturingPicker:
            def __init__(
                self,
                icon_provider,
                workspace_state_model,
                parent=None,
                bid_areas=None,
                save_fn=None,
                used_uids=None,
                used_uids_fn=None,
                on_saved_fn=None,
                bid_ref=None,
                *,
                save_async_fn=None,
            ):
                self._save_fn = save_fn
                self._on_saved_fn = on_saved_fn
                workspace_models.append(workspace_state_model)

            def set_interactive(self, _enabled):
                pass

            def get_selected_uid(self):
                return "area-2"

            def has_saved_changes(self):
                return True

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        def exec_picker(picker, _event_bus):
            picker._save_fn(SimpleNamespace(deleted_uids=[]))
            picker._on_saved_fn()
            return QtWidgets.QDialog.DialogCode.Accepted

        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=event_bus,
            area_callbacks=_area_callbacks(load=load_areas, save_areas_fn=save_areas),
            refresh_areas_fn=refresh_areas,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        area_changes = []
        bar.area_change_requested.connect(
            lambda file_path, page_uid, area_uid: area_changes.append(
                (file_path, page_uid, area_uid)
            )
        )
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"))
        bar.load_page("page-1", 1.0, 1.0, "")
        bar.set_interactive(True)
        try:
            settings_bar = importlib.import_module(
                "ost_visualizer.presentation.components.settings_bar"
            )

            old_dialog = settings_bar.BidAreaPickerDialog
            old_exec = settings_bar.exec_with_ost_blocking
            settings_bar.BidAreaPickerDialog = CapturingPicker
            settings_bar.exec_with_ost_blocking = exec_picker
            try:
                bar._on_area_browse()
            finally:
                settings_bar.BidAreaPickerDialog = old_dialog
                settings_bar.exec_with_ost_blocking = old_exec
            self.warning.assert_not_called()
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(save_calls[0][:2], ("db.mdb", "bid-1"))
            self.assertEqual(
                save_calls[0][3]["publish_database_refreshed_after_write"], False
            )
            self.assertEqual(refresh_calls, [("db.mdb", "bid-1", ())])
            self.assertEqual(len(area_events), 1)
            self.assertEqual(area_events[0]["database_id"], "db.mdb")
            self.assertEqual(area_events[0]["bid_uid"], "bid-1")
            self.assertTrue(area_events[0]["local_completion"])
            self.assertTrue(area_events[0]["page_controls_projected"])
            self.assertEqual(load_calls, [("db.mdb", "bid-1")] * 2)
            self.assertEqual(workspace_models, [bar._workspace_state_model])
            self.assertEqual(bar.area_combo.get_current_area_uid(), "area-2")
            self.assertEqual(area_changes, [("db.mdb", "page-1", "area-2")])
        finally:
            bar.deleteLater()

    def test_page_settings_area_picker_ignores_callbacks_after_bid_is_cleared(self):
        save_calls = []
        refresh_calls = []

        class CapturingPicker:
            def __init__(
                self,
                icon_provider,
                workspace_state_model,
                parent=None,
                bid_areas=None,
                save_fn=None,
                used_uids=None,
                used_uids_fn=None,
                on_saved_fn=None,
                bid_ref=None,
                *,
                save_async_fn=None,
            ):
                self._save_fn = save_fn
                self._on_saved_fn = on_saved_fn

            def get_selected_uid(self):
                return "area-2"

            def has_saved_changes(self):
                return False

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [],
                save_areas_fn=lambda *args, **kwargs: save_calls.append((args, kwargs)),
            ),
            refresh_areas_fn=refresh_calls.append,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"))
        bar.load_page("page-1", 1.0, 1.0, "")
        bar.set_interactive(True)

        def exec_picker(picker, _event_bus):
            bar.clear_bid()
            self.assertIsNone(picker._save_fn(object()))
            picker._on_saved_fn()
            return QtWidgets.QDialog.DialogCode.Accepted

        try:
            settings_bar = importlib.import_module(
                "ost_visualizer.presentation.components.settings_bar"
            )

            old_dialog = settings_bar.BidAreaPickerDialog
            old_exec = settings_bar.exec_with_ost_blocking
            settings_bar.BidAreaPickerDialog = CapturingPicker
            settings_bar.exec_with_ost_blocking = exec_picker
            try:
                bar._on_area_browse()
            finally:
                settings_bar.BidAreaPickerDialog = old_dialog
                settings_bar.exec_with_ost_blocking = old_exec
            self.assertEqual(save_calls, [])
            self.assertEqual(refresh_calls, [])
            self.assertIsNone(bar._bid_ref)
        finally:
            bar.deleteLater()

    def test_bid_areas_that_cannot_be_loaded_for_the_picker_are_reported(self):
        failure = OSError("database is offline")
        loads = []

        def load_areas(_file_path, _bid_uid):
            loads.append(True)
            if len(loads) > 1:
                raise failure
            return []

        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            area_callbacks=_area_callbacks(
                load=load_areas, save_areas_fn=lambda *args, **kwargs: None
            ),
            refresh_areas_fn=lambda *_args: None,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        try:
            bar.load_bid_areas(BidRef("db.mdb", "bid-1"))
            bar.load_page("page-1", 1.0, 1.0, "")
            bar.set_interactive(True)
            settings_bar = importlib.import_module(
                "ost_visualizer.presentation.components.settings_bar"
            )

            with (
                patch.object(settings_bar, "show_warning") as warning,
                patch.object(
                    settings_bar,
                    "exec_with_ost_blocking",
                    side_effect=AssertionError("no picker without bid areas"),
                ),
            ):
                bar._on_area_browse()
            warning.assert_called_once_with(
                bar,
                SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE,
                SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
                failure,
                context="Failed to load bid areas for picker",
            )
        finally:
            bar.deleteLater()

    def test_page_settings_area_picker_stops_after_bar_is_destroyed(self):
        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [],
                save_areas_fn=lambda *_args, **_kwargs: {},
            ),
            refresh_areas_fn=lambda _file_path: self.fail(
                "destroyed page settings must not refresh areas"
            ),
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"))
        bar.load_page("page-1", 1.0, 1.0, "")
        bar.set_interactive(True)
        picker_cleanups = []

        class DestroyingPicker(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(None)

            def get_selected_uid(self):
                raise _destroyed_area_picker()

            def has_saved_changes(self):
                raise _destroyed_area_picker()

            def cleanup(self):
                picker_cleanups.append(True)

        def execute(picker, _event_bus):
            delete(bar)
            return QtWidgets.QDialog.DialogCode.Accepted

        with (
            patch(
                "ost_visualizer.presentation.components.settings_bar."
                "BidAreaPickerDialog",
                DestroyingPicker,
            ),
            patch(
                "ost_visualizer.presentation.components.settings_bar."
                "exec_with_ost_blocking",
                side_effect=execute,
            ),
        ):
            bar._on_area_browse()
        self.assertEqual(picker_cleanups, [True])

    def test_page_settings_area_picker_uses_async_save_without_sync_refresh(self):
        async_calls = []
        sync_calls = []
        refresh_calls = []

        class CapturingPicker:
            def __init__(
                self,
                icon_provider,
                workspace_state_model,
                parent=None,
                bid_areas=None,
                save_fn=None,
                used_uids=None,
                used_uids_fn=None,
                on_saved_fn=None,
                bid_ref=None,
                *,
                save_async_fn=None,
            ):
                self._save_async_fn = save_async_fn
                self._on_saved_fn = on_saved_fn

            def get_selected_uid(self):
                return "area-2"

            def has_saved_changes(self):
                return True

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        def save_async(bid_ref, changes, completed):
            async_calls.append((bid_ref, changes))
            completed(True, {"new-0": "area-2"})
            return True

        def exec_picker(picker, _event_bus):
            self.assertTrue(
                picker._save_async_fn(
                    {"new": [{"uid": "new-0", "name": "Area 2"}]},
                    lambda _success, _uid_map: None,
                )
            )
            picker._on_saved_fn()
            return QtWidgets.QDialog.DialogCode.Accepted

        area = BidArea("area-2", "bid-1", "", "Area 2", 1)
        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [area],
                save_areas_fn=lambda *args, **kwargs: sync_calls.append((args, kwargs)),
                save_areas_async_fn=save_async,
            ),
            refresh_areas_fn=refresh_calls.append,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        bar.load_bid_areas(BidRef("sql-database", "bid-1"))
        bar.load_page("page-1", 1.0, 1.0, "")
        bar.set_interactive(True)
        try:
            settings_bar = importlib.import_module(
                "ost_visualizer.presentation.components.settings_bar"
            )

            old_dialog = settings_bar.BidAreaPickerDialog
            old_exec = settings_bar.exec_with_ost_blocking
            settings_bar.BidAreaPickerDialog = CapturingPicker
            settings_bar.exec_with_ost_blocking = exec_picker
            try:
                bar._on_area_browse()
            finally:
                settings_bar.BidAreaPickerDialog = old_dialog
                settings_bar.exec_with_ost_blocking = old_exec
            self.assertEqual(len(async_calls), 1)
            self.assertEqual(async_calls[0][0], BidRef("sql-database", "bid-1"))
            self.assertEqual(
                async_calls[0][1], {"new": [{"uid": "new-0", "name": "Area 2"}]}
            )
            self.assertEqual(sync_calls, [])
            self.assertEqual(refresh_calls, [])
            self.assertEqual(bar.area_combo.get_current_area_uid(), "area-2")
        finally:
            bar.deleteLater()

    def test_page_settings_area_picker_uses_sync_save_when_database_is_not_async(self):
        captured = {}
        sync_calls = []
        async_calls = []

        class CapturingPicker:
            def __init__(
                self,
                icon_provider,
                workspace_state_model,
                parent=None,
                bid_areas=None,
                save_fn=None,
                used_uids=None,
                used_uids_fn=None,
                on_saved_fn=None,
                bid_ref=None,
                *,
                save_async_fn=None,
            ):
                captured["save_fn"] = save_fn
                captured["save_async_fn"] = save_async_fn

            def get_selected_uid(self):
                return None

            def has_saved_changes(self):
                return False

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        def exec_picker(picker, _event_bus):
            return QtWidgets.QDialog.DialogCode.Rejected

        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=EventBus(),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [],
                save_areas_fn=lambda *args, **kwargs: sync_calls.append((args, kwargs)),
                save_areas_async_fn=lambda *args: async_calls.append(args),
                uses_async_areas_fn=lambda file_path: file_path == "sql-database",
            ),
            refresh_areas_fn=lambda *_args: [],
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        bar.load_bid_areas(BidRef("local.mdb", "bid-1"))
        bar.load_page("page-1", 1.0, 1.0, "")
        bar.set_interactive(True)
        try:
            with (
                patch(
                    "ost_visualizer.presentation.components.settings_bar."
                    "BidAreaPickerDialog",
                    CapturingPicker,
                ),
                patch(
                    "ost_visualizer.presentation.components.settings_bar."
                    "exec_with_ost_blocking",
                    exec_picker,
                ),
            ):
                bar._on_area_browse()
            self.assertIsNotNone(captured["save_fn"])
            self.assertIsNone(captured["save_async_fn"])
            self.assertEqual(async_calls, [])
        finally:
            bar.deleteLater()

    def test_page_settings_area_picker_refresh_failure_warns_and_keeps_area(self):
        area_events = []
        event_bus = EventBus()
        event_bus.subscribe(
            AppEvents.REMOTE_AREAS_CHANGED, lambda **event: area_events.append(event)
        )
        captured = {}
        results = []

        class CapturingPicker:
            def __init__(
                self,
                icon_provider,
                workspace_state_model,
                parent=None,
                bid_areas=None,
                save_fn=None,
                used_uids=None,
                used_uids_fn=None,
                on_saved_fn=None,
                bid_ref=None,
                *,
                save_async_fn=None,
            ):
                captured["save_fn"] = save_fn
                captured["on_saved_fn"] = on_saved_fn

            def get_selected_uid(self):
                return "area-2"

            def has_saved_changes(self):
                return True

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        def exec_picker(picker, _event_bus):
            results.append(captured["save_fn"](SimpleNamespace(deleted_uids=[])))
            captured["on_saved_fn"]()
            return QtWidgets.QDialog.DialogCode.Accepted

        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=event_bus,
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [
                    BidArea("area-1", "bid-1", "", "Area 1", 0)
                ],
                save_areas_fn=lambda *args, **kwargs: {"new_0": "area-2"},
            ),
            refresh_areas_fn=lambda *_args: None,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        area_changes = []
        bar.area_change_requested.connect(lambda *args: area_changes.append(args))
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"))
        bar.load_page("page-1", 1.0, 1.0, "area-1")
        bar.set_interactive(True)
        try:
            with (
                patch(
                    "ost_visualizer.presentation.components.settings_bar."
                    "BidAreaPickerDialog",
                    CapturingPicker,
                ),
                patch(
                    "ost_visualizer.presentation.components.settings_bar."
                    "exec_with_ost_blocking",
                    exec_picker,
                ),
                patch(
                    "ost_visualizer.presentation.components.settings_bar.show_warning"
                ) as warning,
            ):
                bar._on_area_browse()
            warning.assert_called_once()
            self.assertEqual(warning.call_args.args[1], SETTINGS_BAR_TITLE_BID_AREAS)
            self.assertTrue(results[0].write_success)
            self.assertFalse(results[0].reload_success)
            self.assertEqual(area_events, [])
            self.assertEqual(area_changes, [])
            self.assertEqual(bar.area_combo.get_current_area_uid(), "area-1")
        finally:
            bar.deleteLater()


class _AreaPickerStub:
    captured: ClassVar[dict] = {}

    def __init__(
        self,
        icon_provider,
        workspace_state_model,
        parent=None,
        bid_areas=None,
        save_fn=None,
        used_uids=None,
        used_uids_fn=None,
        on_saved_fn=None,
        bid_ref=None,
        *,
        save_async_fn=None,
    ):
        self.captured.update(
            save_fn=save_fn,
            save_async_fn=save_async_fn,
            on_saved_fn=on_saved_fn,
            used_uids=used_uids,
            used_uids_fn=used_uids_fn,
            bid_ref=bid_ref,
            parent=parent,
        )

    def get_selected_uid(self):
        return None

    def cleanup(self):
        pass

    def deleteLater(self):
        pass


class SettingsBarAreaPickerBranchTests(unittest.TestCase):
    def setUp(self):
        _master_data_support__app()
        _AreaPickerStub.captured = {}
        warning = patch(f"{SettingsBar.__module__}.show_warning")
        self.warning = warning.start()
        self.addCleanup(warning.stop)
        self.area_events = []
        self.event_bus = EventBus()
        self.event_bus.subscribe(
            AppEvents.REMOTE_AREAS_CHANGED,
            lambda **event: self.area_events.append(event),
        )

    def _bar(self, bid_ref, page_area_uid="", **kwargs):
        bar = _master_data_support_MasterSettingsBar(
            _master_data_support_FakeIconProvider(),
            event_bus=self.event_bus,
            **{
                "ui_access_manager": SimpleNamespace(is_allowed=lambda _feature: True),
                **kwargs,
            },
            get_page_fn=lambda uid, pages={}: pages.setdefault(uid, object()),
        )
        self.addCleanup(bar.deleteLater)
        bar.load_bid_areas(bid_ref)
        bar.load_page("page-1", 1.0, 1.0, page_area_uid)
        bar.set_interactive(True)
        return bar

    def _browse(self, bar, exec_picker):
        with (
            patch(
                "ost_visualizer.presentation.components.settings_bar."
                "BidAreaPickerDialog",
                _AreaPickerStub,
            ),
            patch(
                "ost_visualizer.presentation.components.settings_bar."
                "exec_with_ost_blocking",
                exec_picker,
            ),
        ):
            bar._on_area_browse()

    def test_a_refused_area_save_names_a_locked_bid(self):
        generic = "Your change was not saved. The operation could not be completed."
        locked = "Your change was not saved. The bid is locked."
        lasting = {"unsaved_change": True, "repeated": True, "still_true": None}
        for sql, state, boxes, notices in (
            (True, "locked", [], [(locked, lasting)]),
            (True, "no permission", [], []),
            (True, "replaced", [], []),
            (False, "locked", [("Bid Areas", locked)], []),
            (False, "no permission", [("Bid Areas", generic)], []),
            (False, "replaced", [("Bid Areas", generic)], []),
        ):
            with self.subTest(sql=sql, state=state):
                access = SimpleNamespace(
                    is_allowed=lambda _feature: True,
                    is_bid_locked=lambda state=state: state != "no permission",
                )
                saves = []
                bar = self._bar(
                    BidRef("database", "bid-1"),
                    area_callbacks=_area_callbacks(
                        load=lambda _file_path, _bid_uid: [
                            BidArea("area-1", "bid-1", "", "Main", 1)
                        ],
                        save_areas_fn=lambda *args, _saves=saves, **_kwargs: (
                            _saves.append(args)
                        ),
                        save_areas_async_fn=(
                            lambda *args, _saves=saves: _saves.append(args)
                        ),
                        uses_async_areas_fn=lambda _file_path, sql=sql: sql,
                    ),
                    refresh_areas_fn=lambda *_args: [],
                    ui_access_manager=access,
                )
                shown = []
                told = []
                self.event_bus.subscribe(
                    AppEvents.STATUS_NOTICE,
                    lambda message="", told=told, **options: told.append(
                        (message, options)
                    ),
                )

                def record(_parent, title, message, *_args, shown=shown, **_options):
                    shown.append((title, message))

                def exec_picker(
                    picker,
                    _event_bus,
                    access=access,
                    bar=bar,
                    shown=shown,
                    told=told,
                    state=state,
                    boxes=boxes,
                    notices=notices,
                ):
                    if state == "replaced":
                        bar.load_bid_areas(BidRef("database", "bid-2"))
                    else:
                        access.is_allowed = lambda _feature: False
                    picker.show()
                    picker.tree.topLevelItem(0).setText(0, "Typed")
                    for attempt in (1, 2):
                        picker.accept()
                        self.assertEqual(shown, boxes * attempt)
                        self.assertEqual(told, notices * attempt)
                        self.assertTrue(picker.isVisible())
                        self.assertEqual(picker.tree.topLevelItem(0).text(0), "Typed")
                    picker._save_controller.cancel()
                    picker.hide()
                    return QtWidgets.QDialog.DialogCode.Rejected

                module = "ost_visualizer.presentation.components.settings_bar"
                with (
                    patch(f"{module}.exec_with_ost_blocking", exec_picker),
                    patch(f"{module}.show_warning", record),
                    patch(
                        "ost_visualizer.presentation.dialogs.areas_dialog.show_warning",
                        record,
                    ),
                ):
                    bar._on_area_browse()
                self.assertEqual(saves, [])

    def test_async_area_save_for_a_replaced_bid_completes_as_failed(self):
        async_calls = []
        completions = []
        returned = []
        bar = self._bar(
            BidRef("sql-database", "bid-1"),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [],
                save_areas_async_fn=lambda *args: async_calls.append(args) or True,
            ),
            refresh_areas_fn=lambda *_args: [],
        )

        def exec_picker(_picker, _event_bus):
            self.assertIsNone(_AreaPickerStub.captured["save_fn"])
            bar.load_bid_areas(BidRef("sql-database", "bid-2"))
            returned.append(
                _AreaPickerStub.captured["save_async_fn"](
                    {"new": []}, lambda *args: completions.append(args)
                )
            )
            return QtWidgets.QDialog.DialogCode.Rejected

        self._browse(bar, exec_picker)
        self.assertEqual(returned, [False])
        self.assertEqual(completions, [(False, None)])
        self.assertEqual(async_calls, [])

    def test_async_area_picker_projects_sync_refresh_without_publishing(self):
        area = BidArea("area-2", "bid-1", "", "Area 2", 1)
        bar = self._bar(
            BidRef("sql-database", "bid-1"),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [],
                save_areas_fn=lambda *args, **kwargs: {"new_0": "area-2"},
                save_areas_async_fn=lambda *args: True,
            ),
            refresh_areas_fn=lambda *_args: [area],
        )

        def exec_picker(_picker, _event_bus):
            _AreaPickerStub.captured["save_fn"](SimpleNamespace(deleted_uids=[]))
            _AreaPickerStub.captured["on_saved_fn"]()
            return QtWidgets.QDialog.DialogCode.Rejected

        self._browse(bar, exec_picker)
        self.assertEqual(self.area_events, [])

    def test_sync_area_picker_publishes_refreshed_areas_once(self):
        area = BidArea("area-2", "bid-1", "", "Area 2", 1)
        bar = self._bar(
            BidRef("db.mdb", "bid-1"),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [],
                save_areas_fn=lambda *args, **kwargs: {"new_0": "area-2"},
            ),
            refresh_areas_fn=lambda *_args: [area],
        )

        def exec_picker(_picker, _event_bus):
            _AreaPickerStub.captured["save_fn"](SimpleNamespace(deleted_uids=[]))
            _AreaPickerStub.captured["on_saved_fn"]()
            return QtWidgets.QDialog.DialogCode.Rejected

        self._browse(bar, exec_picker)
        self.assertEqual(len(self.area_events), 1)
        self.assertEqual(self.area_events[0]["database_id"], "db.mdb")
        self.assertEqual(self.area_events[0]["bid_uid"], "bid-1")
        self.assertTrue(self.area_events[0]["local_completion"])
        self.assertTrue(self.area_events[0]["page_controls_projected"])

    def test_rejected_picker_clears_page_area_removed_by_the_save(self):
        area = BidArea("area-1", "bid-1", "", "Area 1", 1)
        bar = self._bar(
            BidRef("db.mdb", "bid-1"),
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: [area],
                save_areas_fn=lambda *args, **kwargs: {},
            ),
            refresh_areas_fn=lambda *_args: [],
        )
        bar.load_bid_areas(BidRef("db.mdb", "bid-1"), areas=[area])
        bar.load_page("page-1", 1.0, 1.0, "area-1")
        area_changes = []
        bar.area_change_requested.connect(lambda *args: area_changes.append(args))

        def exec_picker(_picker, _event_bus):
            _AreaPickerStub.captured["save_fn"](
                SimpleNamespace(deleted_uids=["area-1"])
            )
            _AreaPickerStub.captured["on_saved_fn"]()
            return QtWidgets.QDialog.DialogCode.Rejected

        self._browse(bar, exec_picker)
        self.assertEqual(area_changes, [("db.mdb", "page-1", "")])

    def _bar_with_stored_area(self, again):
        def stored():
            return [BidArea("area-1", "bid-1", "", "Area 1", 1)]

        reads = [stored, stored, again]
        bar = self._bar(
            BidRef("db.mdb", "bid-1"),
            page_area_uid="area-1",
            area_callbacks=_area_callbacks(
                load=lambda _file_path, _bid_uid: reads.pop(0)(),
                save_areas_fn=lambda *args, **kwargs: {},
            ),
            refresh_areas_fn=lambda *_args: [],
        )
        changes = []
        bar.area_change_requested.connect(lambda *args: changes.append(args))
        return bar, changes

    def test_areas_that_cannot_be_read_again_leave_the_page_area_alone(self):
        failure = OSError("file in use")
        for unread, error in (
            (lambda: None, None),
            (Mock(side_effect=failure), failure),
        ):
            for answer, selected in (
                (QtWidgets.QDialog.DialogCode.Rejected, None),
                (QtWidgets.QDialog.DialogCode.Accepted, "area-1"),
            ):
                with self.subTest(error=error, answer=answer):
                    bar, changes = self._bar_with_stored_area(unread)
                    with (
                        patch(f"{SettingsBar.__module__}.show_warning") as warning,
                        patch.object(
                            _AreaPickerStub,
                            "get_selected_uid",
                            lambda _picker, uid=selected: uid,
                        ),
                    ):
                        self._browse(bar, lambda *_args, code=answer: code)
                    self.assertEqual(changes, [])
                    self.assertEqual(bar.get_selected_area_uid(), "area-1")
                    warning.assert_called_once_with(
                        bar,
                        SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE,
                        SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
                        error,
                        context="Failed to read the bid areas again",
                    )

    def test_a_cancelled_window_without_a_save_never_clears_the_page_area(self):
        bar, changes = self._bar_with_stored_area(list)
        self._browse(bar, lambda *_args: QtWidgets.QDialog.DialogCode.Rejected)
        self.assertEqual(changes, [])

    def test_saved_areas_that_cannot_be_read_again_leave_the_page_area_alone(self):
        def save_and_cancel(*_args):
            _AreaPickerStub.captured["on_saved_fn"]()
            return QtWidgets.QDialog.DialogCode.Rejected

        bar, changes = self._bar_with_stored_area(lambda: None)
        with patch(f"{SettingsBar.__module__}.show_warning") as warning:
            self._browse(bar, save_and_cancel)
        self.assertEqual(changes, [])
        self.assertEqual(bar.get_selected_area_uid(), "area-1")
        warning.assert_called_once_with(
            bar,
            SETTINGS_BAR_TITLE_BID_AREAS,
            SETTINGS_BAR_MESSAGE_THE_AREAS_WERE_SAVED_BUT_COULD,
            None,
            context="Failed to read the bid areas again",
        )

    def test_a_save_that_keeps_the_page_area_never_clears_it(self):
        def save_and_cancel(*_args):
            _AreaPickerStub.captured["on_saved_fn"]()
            return QtWidgets.QDialog.DialogCode.Rejected

        area = BidArea("area-1", "bid-1", "", "Area 1", 1)
        for page_area in ("area-1", ""):
            with self.subTest(page_area=page_area):
                bar, changes = self._bar_with_stored_area(lambda: [area])
                bar.load_page("page-1", 1.0, 1.0, page_area)
                self._browse(bar, save_and_cancel)
                self.assertEqual(changes, [])
                self.assertEqual(bar.get_selected_area_uid(), page_area)

    def test_a_cancelled_window_shows_the_areas_as_they_are_stored_now(self):
        now = [
            BidArea("area-1", "bid-1", "", "Area 1", 1),
            BidArea("area-2", "bid-1", "", "Area 2", 2),
        ]
        bar, changes = self._bar_with_stored_area(lambda: now)
        bar.update_area_usage({"area-1", "area-2"}, {"area-2"})
        self._browse(bar, lambda *_args: QtWidgets.QDialog.DialogCode.Rejected)
        items = bar.area_combo._area_items
        self.assertFalse(items["area-1"].font().bold())
        self.assertTrue(items["area-2"].font().bold())
        self.assertEqual(changes, [])
        self.assertEqual(bar.get_selected_area_uid(), "area-1")

    def test_the_area_window_does_not_open_without_a_page_a_list_or_a_save(self):
        area = BidArea("area-1", "bid-1", "", "Area 1", 1)
        for missing in ("nothing", "page", "list", "save"):
            with self.subTest(missing=missing):
                bar = self._bar(
                    BidRef("database", "bid-1"),
                    area_callbacks=SettingsBarAreaCallbacks(
                        load_areas_fn=lambda *_args: [area],
                        load_areas_to_edit_fn=lambda *_args, missing=missing: (
                            None if missing == "list" else [area]
                        ),
                        save_areas_fn=(
                            None if missing == "save" else lambda *_args: None
                        ),
                    ),
                    refresh_areas_fn=lambda *_args: [],
                )
                if missing == "page":
                    bar._get_page_fn = lambda _uid: None
                opened = Mock(return_value=QtWidgets.QDialog.DialogCode.Rejected)
                with patch(f"{SettingsBar.__module__}.exec_with_ost_blocking", opened):
                    bar.area_browse_btn.click()
                self.assertEqual(opened.call_count, int(missing == "nothing"))

    def test_a_save_answer_reaches_the_area_window_and_a_failed_one_reads_nothing(self):
        for answer, reads in (({"new_0": "area-2"}, 1), (False, 0)):
            with self.subTest(answer=answer):
                refresh = Mock(return_value=[])
                bar = self._bar(
                    BidRef("db.mdb", "bid-1"),
                    area_callbacks=_area_callbacks(
                        load=lambda *_args: [],
                        save_areas_fn=lambda *_args, answer=answer, **_options: answer,
                    ),
                    refresh_areas_fn=refresh,
                )
                answers = []

                def exec_picker(_picker, _event_bus, answers=answers):
                    save = _AreaPickerStub.captured["save_fn"]
                    answers.append(save(SimpleNamespace(deleted_uids=[])))
                    return QtWidgets.QDialog.DialogCode.Rejected

                self._browse(bar, exec_picker)
                self.assertEqual(answers, [answer])
                self.assertEqual(refresh.call_count, reads)

    def test_the_area_window_does_not_open_without_the_right_to_edit_pages(self):
        for allowed in (True, False):
            with self.subTest(allowed=allowed):
                opened = []
                bar = self._bar(
                    BidRef("database", "bid-1"),
                    area_callbacks=_area_callbacks(
                        load=lambda *_args: [], save_areas_fn=lambda *_args: None
                    ),
                    refresh_areas_fn=lambda *_args: [],
                    ui_access_manager=SimpleNamespace(
                        is_allowed=lambda _feature, allowed=allowed: allowed
                    ),
                )

                def exec_picker(picker, _event_bus, opened=opened):
                    opened.append(picker)
                    return QtWidgets.QDialog.DialogCode.Rejected

                self._browse(bar, exec_picker)
                self.assertEqual(len(opened), int(allowed))

    def test_the_area_window_asks_which_areas_are_in_use_when_it_needs_them(self):
        in_use = {"area-1"}
        bar = self._bar(
            BidRef("database", "bid-1"),
            area_callbacks=_area_callbacks(
                load=lambda *_args: [],
                save_areas_fn=lambda *_args: None,
                used_area_uids_fn=lambda: set(in_use),
            ),
            refresh_areas_fn=lambda *_args: [],
        )
        self._browse(bar, lambda *_args: QtWidgets.QDialog.DialogCode.Rejected)
        in_use.add("area-2")
        self.assertEqual(
            _AreaPickerStub.captured["used_uids_fn"](), {"area-1", "area-2"}
        )

    def test_the_area_window_gets_the_bid_and_its_areas_in_use(self):
        bid_ref = BidRef("database", "bid-1")
        bar = self._bar(
            bid_ref,
            area_callbacks=_area_callbacks(
                load=lambda *_args: [], save_areas_fn=lambda *_args: None
            ),
            refresh_areas_fn=lambda *_args: [],
        )
        bar.update_area_usage({"area-1"})
        self._browse(bar, lambda *_args: QtWidgets.QDialog.DialogCode.Rejected)
        self.assertIs(_AreaPickerStub.captured["parent"], bar)
        self.assertEqual(_AreaPickerStub.captured["bid_ref"], bid_ref)
        self.assertEqual(_AreaPickerStub.captured["used_uids"], {"area-1"})

    def test_areas_in_use_are_bold_after_the_window_closes(self):
        area = BidArea("area-1", "bid-1", "", "Area 1", 1)
        for saved in (True, False):
            with self.subTest(saved=saved):
                bar, _changes = self._bar_with_stored_area(lambda: [area])
                bar.update_area_usage({"area-1"})

                def exec_picker(_picker, _event_bus, saved=saved):
                    if saved:
                        _AreaPickerStub.captured["on_saved_fn"]()
                    return QtWidgets.QDialog.DialogCode.Rejected

                self._browse(bar, exec_picker)
                self.assertTrue(bar.area_combo._area_items["area-1"].font().bold())

    def test_an_area_marked_in_a_cancelled_window_is_not_chosen(self):
        areas = [
            BidArea("area-1", "bid-1", "", "Area 1", 1),
            BidArea("area-2", "bid-1", "", "Area 2", 2),
        ]
        bar, changes = self._bar_with_stored_area(lambda: areas)
        with patch.object(
            _AreaPickerStub, "get_selected_uid", lambda _picker: "area-2"
        ):
            self._browse(bar, lambda *_args: QtWidgets.QDialog.DialogCode.Rejected)
        self.assertEqual(changes, [])
        self.assertEqual(bar.get_selected_area_uid(), "area-1")

    def test_an_area_is_not_applied_to_another_bid_or_page(self):
        area = BidArea("area-1", "bid-1", "", "Area 1", 1)

        def other_bid(bar):
            bar.load_bid_areas(BidRef("db.mdb", "bid-2"), areas=[area], selected_uid="")

        def no_bid(bar):
            bar.clear_bid()
            bar.load_page("page-1", 1.0, 1.0, "")

        def other_page(bar):
            bar.load_page("page-2", 1.0, 1.0, "")

        for replace in (other_bid, no_bid, other_page):
            for closing in (False, True):
                with self.subTest(change=replace.__name__, closing=closing):
                    bar, changes = self._bar_with_stored_area(lambda: [area])

                    def exec_picker(*_args, bar=bar, closing=closing, replace=replace):
                        if not closing:
                            replace(bar)
                        return QtWidgets.QDialog.DialogCode.Accepted

                    def cleanup(_picker, bar=bar, closing=closing, replace=replace):
                        if closing:
                            replace(bar)

                    with patch.multiple(
                        _AreaPickerStub,
                        get_selected_uid=lambda _picker: "area-1",
                        cleanup=cleanup,
                    ):
                        self._browse(bar, exec_picker)
                    self.assertEqual(changes, [])
                    self.assertEqual(bar.get_selected_area_uid(), "")

    def test_a_closed_area_window_is_deleted(self):
        bar, _changes = self._bar_with_stored_area(list)
        pickers = []

        def exec_picker(picker, _event_bus):
            pickers.append(picker)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch(f"{SettingsBar.__module__}.exec_with_ost_blocking", exec_picker):
            bar._on_area_browse()
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.DeferredDelete
        )
        self.assertEqual([isValid(picker) for picker in pickers], [False])

    def test_a_bar_that_cannot_read_areas_is_empty_and_opens_no_window(self):
        bar = self._bar(
            BidRef("database", "bid-1"),
            area_callbacks=SettingsBarAreaCallbacks(save_areas_fn=lambda *_args: None),
            refresh_areas_fn=lambda *_args: [],
        )
        self.assertEqual(set(bar.area_combo._area_items), {"", "0"})
        self.assertFalse(bar.is_unread)
        opened = Mock()
        self._browse(bar, opened)
        opened.assert_not_called()
        self.warning.assert_not_called()

    def test_a_page_without_a_bid_requests_nothing(self):
        bar = self._bar(
            BidRef("database", "bid-1"),
            area_callbacks=_area_callbacks(
                load=lambda *_args: [], save_areas_fn=lambda *_args: None
            ),
            refresh_areas_fn=lambda *_args: [],
        )
        bar.clear_bid()
        bar.load_page("page-1", 1.0, 1.0, "")
        requests = Mock()
        for signal in (
            bar.scale_change_requested,
            bar.custom_scale_requested,
            bar.area_change_requested,
        ):
            signal.connect(requests)
        for index in (0, bar.scale_combo.count() - 1):
            bar._on_scale_activated(index)
        bar._on_area_activated("area-1")
        opened = Mock()
        self._browse(bar, opened)
        requests.assert_not_called()
        opened.assert_not_called()
        self.warning.assert_not_called()
