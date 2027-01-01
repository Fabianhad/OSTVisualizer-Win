import os
import sqlite3
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.dtos.collaboration_dtos import (
    DatabaseMutationResult,
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ost_visualizer.application.dtos.export_dto import ExportRequestDto
from ost_visualizer.application.interfaces.i_exporter import IExportStrategy
from ost_visualizer.application.services.export_service import ExportService
from ost_visualizer.application.services.page_visualization_metadata_service import (
    PageVisualizationMetadataService,
)
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
)
from ost_visualizer.application.use_cases.project.update_all_layers_show_use_case import (
    UpdateAllLayersShowUseCase,
)
from ost_visualizer.application.use_cases.project.update_layer_show_use_case import (
    UpdateLayerShowUseCase,
)
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.layer import BidLayer, merge_layers_for_bid
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from tests.domain.services.test_project_data_service import _real_service
from tests.helpers.mdb.operations import _SqliteMdbOps
from tests.presentation.coordinators.test_ui_event_coordinator import (
    _sp3a5i_INTERNAL,
    _sp3a5i_stub_all,
)

BID = BidRef("a.mdb", "7")
LISTED, UNLISTED, OTHER = "11", "10", "12"
IMAGE, UNLISTED_IMAGE = "21", "20"
HTML = "html"


def _stored_layers(listed, unlisted):
    return [
        BidLayer(UNLISTED, "7", "walls ", unlisted, 1),
        BidLayer(OTHER, "7", "Doors", True, 2),
        BidLayer(LISTED, "7", "Walls", listed, 3),
        BidLayer(UNLISTED_IMAGE, "7", " image", unlisted, 4),
        BidLayer(IMAGE, "7", "Image", listed, 5),
        BidLayer("30", "7", "Comments", unlisted, 6),
        BidLayer("31", "7", "comments ", listed, 7),
    ]


class LayersListedAsOneTestCase(unittest.TestCase):
    """The list shows "walls " and "Walls" as one layer; both follow its checkbox."""

    def open(self, *, listed, unlisted, panel=True):
        stored = _stored_layers(listed, unlisted)
        shows = {layer.uid: layer.show for layer in stored}
        self.data, self.model = _real_service(
            bid_conditions=self.conditions(shows), current_bid_ref=BID
        )
        self.model.set_pages(
            {
                "p": Page(
                    "p",
                    "P",
                    layer_visible=unlisted,
                    takeoffs=[
                        Takeoff(f"t{uid}", f"c{uid}", page_uid="p")
                        for uid in (LISTED, UNLISTED, OTHER)
                    ],
                )
            }
        )
        self.model.set_annotations(
            [
                BidAnnotation(
                    uid=f"a{uid}",
                    page_uid="p",
                    annotation_type="line",
                    position=[0, 0, 1, 1],
                    layer_uid=uid,
                    visible=shows[uid],
                )
                for uid in (LISTED, UNLISTED, OTHER, "30")
            ]
        )
        self.model.select_pages(["p"])
        self.data.set_bid_layer_visibility(stored)
        if panel:
            self.data.set_bid_layer_visibility(self.data.get_bid_layer_snapshot())

    @staticmethod
    def conditions(shows):
        return {
            f"c{uid}": Condition(f"c{uid}", layer_uid=uid, layer_visible=shows[uid])
            for uid in (LISTED, UNLISTED, OTHER)
        }

    def shown(self):
        conditions = self.model.bid_conditions
        hidden = self.data.get_hidden_layer_uids()
        return {
            "conditions": [
                uid
                for uid in (LISTED, UNLISTED, OTHER)
                if conditions[f"c{uid}"].layer_visible
            ],
            "annotations": [
                uid
                for uid in (LISTED, UNLISTED, OTHER)
                for annotation in self.model.get_all_annotations()
                if annotation.uid == f"a{uid}" and annotation.visible
            ],
            "not hidden": [
                uid for uid in (LISTED, UNLISTED, OTHER) if uid not in hidden
            ],
            "3D": [
                takeoff.uid[1:]
                for takeoff in self.data.collect_takeoffs_for_pages(["p"]).takeoffs
            ],
        }

    def assert_shown(self, *uids, image=None):
        self.assertEqual(
            self.shown(),
            {
                "conditions": [*uids],
                "annotations": [*uids],
                "not hidden": [*uids],
                "3D": [*uids],
            },
        )
        if image is not None:
            self.assertIs(self.model.get_page("p").layer_visible, image)


class LayersListedAsOneDataTests(LayersListedAsOneTestCase):
    def test_the_unlisted_layer_follows_the_listed_one_when_a_bid_is_opened(self):
        for listed in (True, False):
            for panel in (False, True):
                with self.subTest(listed=listed, panel=panel):
                    self.open(listed=listed, unlisted=not listed, panel=panel)
                    self.assert_shown(
                        *((LISTED, UNLISTED, OTHER) if listed else (OTHER,)),
                        image=listed,
                    )

    def test_showing_and_hiding_the_listed_layer_takes_the_unlisted_one_along(self):
        for panel in (False, True):
            with self.subTest(panel=panel):
                self.open(listed=False, unlisted=True, panel=panel)
                self.data.update_layer_visibility(LISTED, True)
                self.assert_shown(LISTED, UNLISTED, OTHER, image=False)
                self.data.update_layer_visibility(LISTED, False)
                self.assert_shown(OTHER, image=False)
                self.data.update_layer_visibility(OTHER, False)
                self.assert_shown()

    def test_showing_and_hiding_all_takes_the_unlisted_one_along(self):
        for panel in (False, True):
            with self.subTest(panel=panel):
                self.open(listed=True, unlisted=False, panel=panel)
                self.data.update_all_layer_visibility(False)
                self.assert_shown(image=False)
                self.data.update_all_layer_visibility(True)
                self.assert_shown(LISTED, UNLISTED, OTHER, image=True)

    def test_a_shared_layer_that_the_bids_own_one_replaces_follows_it(self):
        for panel in (False, True):
            with self.subTest(panel=panel):
                self.open(listed=True, unlisted=False)
                self.model.stored_layer_names = {}
                own = BidLayer(LISTED, "7", "Walls", True, 2)
                shared = BidLayer(
                    UNLISTED, "", "Walls", False, 1, is_template=True, is_locked=True
                )
                self.data.set_bid_layer_visibility([shared, own])
                if panel:
                    self.data.set_bid_layer_visibility([own])
                self.assertEqual(self.data.get_hidden_layer_uids(), set())
                self.data.update_all_layer_visibility(False)
                self.assertEqual(self.data.get_hidden_layer_uids(), {LISTED, UNLISTED})

    def test_a_shared_locked_pair_is_not_hidden_with_all(self):
        shared = [
            BidLayer(uid, "", name, True, 1, is_template=True, is_locked=True)
            for uid, name in ((UNLISTED, "walls "), (LISTED, "Walls"))
        ]
        self.open(listed=True, unlisted=True)
        self.model.stored_layer_names = {}
        self.data.set_bid_layer_visibility(shared)
        for layers in (shared, merge_layers_for_bid(shared)):
            with self.subTest(layers=len(layers)):
                self.data.set_bid_layer_visibility(layers)
                self.data.update_all_layer_visibility(False)
                self.assertEqual(self.data.get_hidden_layer_uids(), set())

    def test_conditions_read_again_follow_the_listed_layer(self):
        self.open(listed=False, unlisted=True)
        self.model.condition_folders_unread = True
        self.data.replace_condition_family(
            BID, self.conditions({LISTED: False, UNLISTED: True, OTHER: True}), {}
        )
        self.assert_shown(OTHER)
        self.assertFalse(self.data.are_condition_folders_unread())

    def test_another_users_change_of_the_listed_layer_moves_both(self):
        self.open(listed=False, unlisted=True)
        self.data.replace_remote_bid_families(
            BID,
            SimpleNamespace(bid_layers=_stored_layers(True, False)),
            {"layers"},
        )
        self.assertIn(UNLISTED, self.shown()["conditions"])
        self.assertEqual(self.data.get_hidden_layer_uids(), {"30"})

    def test_a_layer_deleted_by_another_user_leaves_its_conditions_as_they_are(self):
        self.open(listed=False, unlisted=True)
        self.data.replace_remote_bid_families(
            BID,
            SimpleNamespace(
                bid_layers=[
                    layer
                    for layer in _stored_layers(True, True)
                    if layer.uid != UNLISTED
                ]
            ),
            {"layers"},
        )
        self.assertNotIn(UNLISTED, self.shown()["conditions"])
        self.assertEqual(self.data.get_hidden_layer_uids(), set())

    def test_the_page_image_does_not_follow_another_pair_of_layers(self):
        self.open(listed=True, unlisted=True)
        for image in (True, False):
            with self.subTest(image=image):
                self.model.stored_layer_names = {}
                self.model.get_page("p").layer_visible = image
                self.data.set_bid_layer_visibility(
                    [
                        *_stored_layers(not image, image)[:3],
                        BidLayer(IMAGE, "7", "Image", image, 5),
                    ]
                )
                self.assertIs(self.model.get_page("p").layer_visible, image)

    def test_pages_read_again_follow_the_listed_image_layer(self):
        self.open(listed=False, unlisted=True)
        self.data.replace_remote_bid_families(
            BID,
            SimpleNamespace(
                pages={"p": Page("p", "P", layer_visible=True)},
                page_area_selections={},
            ),
            {"pages"},
        )
        self.assertIs(self.model.get_page("p").layer_visible, False)

    def test_a_deleted_or_renamed_listed_layer_no_longer_leads_the_other(self):
        self.open(listed=False, unlisted=True)
        stored = _stored_layers(False, True)
        self.data.set_bid_layer_visibility(
            merge_layers_for_bid([layer for layer in stored if layer.uid != LISTED])
        )
        self.assertNotIn(UNLISTED, self.data.get_hidden_layer_uids())
        self.assertIn(UNLISTED, self.shown()["conditions"])

    def test_layers_that_are_never_listed_keep_their_own_visibility(self):
        self.open(listed=False, unlisted=True, panel=False)
        self.assertNotIn("30", self.data.get_hidden_layer_uids())
        self.assertIn("31", self.data.get_hidden_layer_uids())

    def test_the_layers_shown_as_one_are_named_with_the_listed_one_first(self):
        self.open(listed=True, unlisted=False)
        self.assertEqual(self.data.get_layer_uids_shown_as(LISTED), [LISTED, UNLISTED])
        self.assertEqual(self.data.get_layer_uids_shown_as(OTHER), [OTHER])
        self.assertEqual(self.data.get_image_layer_uid(), IMAGE)


class LayersListedAsOneExportTests(LayersListedAsOneTestCase):
    def export(self, extension):
        strategy = Mock(spec=IExportStrategy, extension=extension)
        strategy.name = "3D"
        strategy.prepare_title.return_value = "Title"
        strategy.get_export_options.return_value = {}
        strategy.execute_export.return_value = True
        service = ExportService(
            Mock(get_export_strategy=lambda _key: strategy),
            self.data,
            page_metadata_service=Mock(spec=PageVisualizationMetadataService),
        )
        result = service.export(
            Config(), ExportRequestDto(["p"], "3d", "a." + extension)
        )
        self.assertTrue(result.success, result.error_message)
        (conditions, takeoffs, _name), options = strategy.execute_export.call_args
        return conditions, [takeoff.uid[1:] for takeoff in takeoffs], options

    def test_a_model_export_leaves_both_out_or_takes_both(self):
        for listed in (True, False):
            with self.subTest(listed=listed):
                self.open(listed=listed, unlisted=not listed)
                _conditions, takeoffs, _options = self.export("obj")
                self.assertEqual(
                    takeoffs, [LISTED, UNLISTED, OTHER] if listed else [OTHER]
                )

    def test_an_html_export_ties_both_to_the_checkbox_of_the_listed_layer(self):
        for listed in (True, False):
            with self.subTest(listed=listed):
                self.open(listed=listed, unlisted=not listed)
                free = self.model.bid_conditions["free"] = Condition("free")
                conditions, takeoffs, options = self.export(HTML)
                self.assertEqual(conditions["free"], free)
                self.assertEqual(takeoffs, [LISTED, UNLISTED, OTHER])
                self.assertEqual(
                    {uid: conditions[f"c{uid}"].layer_uid for uid in takeoffs},
                    {LISTED: LISTED, UNLISTED: LISTED, OTHER: OTHER},
                )
                self.assertEqual(
                    {layer.uid: layer.show for layer in options["layers"]},
                    {OTHER: True, LISTED: listed, IMAGE: listed},
                )
                self.assertEqual(
                    self.model.bid_conditions[f"c{UNLISTED}"].layer_uid, UNLISTED
                )


class LayersListedAsOneCheckboxTestCase(LayersListedAsOneTestCase):
    def coordinate(self, **layers):
        self.open(**layers)
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator.log = []
        owner = object()
        self.data.get_bid = lambda _ref: owner
        coordinator._is_cleaning_up = False
        coordinator.project_data = self.data
        coordinator.ui_access_manager = SimpleNamespace(is_allowed=lambda _f: True)
        coordinator.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: BID, active_page_uid="p"
        )
        coordinator._sidebar = SimpleNamespace(bid_layers_sidebar=None)
        coordinator.plan_view = Mock(current_page_uid="p")
        coordinator.event_bus = Mock()
        coordinator._deferred_persistence = Mock()
        _sp3a5i_stub_all(
            coordinator,
            *(
                name
                for name in _sp3a5i_INTERNAL
                if name != "_apply_layer_visibility_to_current_plan_view"
            ),
        )
        return coordinator


class LayersListedAsOneCheckboxTests(LayersListedAsOneCheckboxTestCase):
    def click(self, show, **layers):
        coordinator = self.coordinate(**layers)
        self.assertTrue(coordinator.update_layer_visibility_deferred(LISTED, show))
        return coordinator

    def test_the_open_plan_page_and_the_panels_are_told_about_both_layers(self):
        for show in (True, False):
            with self.subTest(show=show):
                coordinator = self.click(show, listed=not show, unlisted=not show)
                self.assertEqual(
                    [
                        call.args[:2]
                        for call in coordinator.plan_view.apply_layer_visibility.mock_calls
                    ],
                    [(LISTED, show), (UNLISTED, show)],
                )
                self.assertEqual(
                    [
                        entry[1]
                        for entry in coordinator.log
                        if entry[0].startswith("_refresh_conditions_sidebar")
                    ],
                    [(LISTED,), (UNLISTED,)],
                )
                tool = "_restore_suspended" if show else "_suspend_active"
                self.assertEqual(
                    [
                        entry[1]
                        for entry in coordinator.log
                        if entry[0].startswith(tool)
                    ],
                    [(LISTED,), (UNLISTED,)],
                )

    def test_the_3d_view_is_drawn_again_when_only_the_unlisted_layer_is_used(self):
        conditions = self.conditions

        def only_unlisted(shows):
            used = conditions(shows)
            used[f"c{LISTED}"].layer_uid = OTHER
            return used

        self.conditions = only_unlisted
        coordinator = self.click(False, listed=True, unlisted=True)
        self.assertIn(
            "_request_or_defer_mesh_refresh", [entry[0] for entry in coordinator.log]
        )

    def test_the_save_names_only_the_listed_layer(self):
        coordinator = self.click(False, listed=True, unlisted=True)
        ((args, _options),) = (
            coordinator._deferred_persistence.schedule_layer_show.call_args_list
        )
        self.assertEqual(args, ("a.mdb", LISTED, False))


class LayersListedAsOneStorageTests(LayersListedAsOneCheckboxTestCase):
    """A change of the listed layer is stored for the unlisted one too."""

    def coordinate_with_a_database(self, shared, shown):
        coordinator = self.coordinate(listed=shown, unlisted=shown)
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.execute("CREATE TABLE Bids (UID INTEGER)")
        self.connection.executemany("INSERT INTO Bids VALUES (?)", [(7,), (8,)])
        self.connection.execute(
            "CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER, Name TEXT, "
            "Show INTEGER, Sequence INTEGER, IsTemplate INTEGER, IsLocked INTEGER)"
        )
        self.connection.executemany(
            "INSERT INTO BidLayers VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                *(
                    (int(layer.uid), 7, layer.name, -layer.show, layer.sequence, 0, 0)
                    for layer in _stored_layers(shown, shown)
                ),
                (40, 8, "Walls", -shown, 1, 0, 0),
                (41, None, "Walls", -shown, 1, -1, -1),
            ],
        )
        writer = _SqliteMdbOps(self.connection)
        service = ProjectWriteService.__new__(ProjectWriteService)
        service._project_data = self.data
        service.is_expected_deferred_write_blocked = lambda *_args: False
        service._bid_write_guard = Mock(
            blocks_active_locked_bid_write=Mock(return_value=False)
        )
        service._stored_setting_readers = {}
        service._update_layer_show = UpdateLayerShowUseCase(writer)
        service._update_all_layers_show = UpdateAllLayersShowUseCase(writer)
        service._sql_collaboration_provider = lambda: SimpleNamespace(
            uses_sql_collaboration=lambda _database: shared,
            queue_request=self.queue_request,
        )
        service._execute_database_mutation = self.execute
        coordinator._project_write_service = service
        coordinator._deferred_persistence = DeferredPersistenceManager(service, None)
        self.addCleanup(coordinator._deferred_persistence.deleteLater)
        return coordinator

    @staticmethod
    def queue_request(request, execute, callback):
        result = execute()
        callback(
            QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=1,
                operation_id=request.operation_id,
                outcome_status=result.outcome_status,
                authoritative_result=result.authoritative_result,
            )
        )
        return 1

    @staticmethod
    def execute(_database, _resources, save, **_options):
        return DatabaseMutationResult(
            operation_id=str(uuid.uuid4()),
            value=save(Mock()),
            outcome_status=MutationOutcomeStatus.COMMITTED,
            commit_attempted=True,
        )

    def stored(self):
        return {
            str(uid)
            for (uid,) in self.connection.execute(
                "SELECT UID FROM BidLayers WHERE Show <> 0"
            )
        }

    def test_the_checkbox_stores_both(self):
        for shared in (False, True):
            for show in (False, True):
                with self.subTest(shared=shared, show=show):
                    coordinator = self.coordinate_with_a_database(shared, not show)
                    before = self.stored()
                    self.assertTrue(
                        coordinator.update_layer_visibility_deferred(LISTED, show)
                    )
                    self.assertTrue(coordinator._deferred_persistence.flush())
                    self.assertEqual(before ^ self.stored(), {LISTED, UNLISTED})

    def test_hide_all_and_show_all_store_both(self):
        for shared in (False, True):
            for show in (False, True):
                with self.subTest(shared=shared, show=show):
                    coordinator = self.coordinate_with_a_database(shared, not show)
                    coordinator._project_read_service = Mock(
                        read_bid_layers=lambda *_bid: self.data.get_bid_layer_snapshot()
                    )
                    self.assertTrue(
                        coordinator.update_all_layers_visibility_deferred(show)
                    )
                    self.assertTrue(coordinator._deferred_persistence.flush())
                    pairs = {LISTED, UNLISTED, IMAGE, UNLISTED_IMAGE}
                    self.assertEqual(
                        self.stored() & {*pairs, OTHER},
                        {*pairs, OTHER} if show else set(),
                    )
                    self.assertEqual(
                        self.stored() & {"40", "41"}, set() if show else {"40", "41"}
                    )


if __name__ == "__main__":
    unittest.main()
