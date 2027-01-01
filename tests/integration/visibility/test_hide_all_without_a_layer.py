import os
import unittest
import uuid
from copy import deepcopy
from itertools import product
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QGraphicsRectItem

from ost_visualizer.application.dtos.collaboration_dtos import (
    AuthoritativeMutationResult,
    MutationOutcomeStatus,
    QueuedMutationResult,
    ResourceRef,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_RECT,
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.layer import LayerSet, is_layer_visible
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.visualization.exporters import pdf_exporter
from tests.application.services.test_mcp_read_service import McpAnswerCase
from tests.helpers.mdb import schema_support as access
from tests.integration.selection import real_window_support
from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
)
from tests.integration.visibility import test_hide_all_shared_layers as hide_all
from tests.presentation.components.plan_view import test_view as plan_view
from tests.presentation.managers.deferred_persistence_support import (
    FakeProjectWriteService,
)

LAYERS = {"walls": "10", "none": None, "blank": "", "unknown": "999"}


class HideAllWithoutALayerTests(unittest.TestCase):
    """Answers 109 and 294 on every surface: takeoffs whose condition has no layer
    stay, annotations without a layer are hidden only with the bid's own Annotation
    layer."""

    def setUp(self):
        self.bid = hide_all.HideAllSharedLayerAgreementTests()
        self.addCleanup(self.bid.doCleanups)
        self.bid.setUpClass()
        self.bid.setUp()
        self.model, self.data = self.bid.aggregate, self.bid.service
        self.model.bid_conditions = {
            uid: Condition(uid=uid, name=uid, layer_uid=layer_uid)
            for uid, layer_uid in LAYERS.items()
        }
        self.page = Page(
            "p",
            "P",
            takeoffs=[
                Takeoff(uid, uid, page_uid="p", position=[1, 1]) for uid in LAYERS
            ],
        )
        self.model.set_pages({"p": self.page})
        self.model.set_annotations(
            [
                BidAnnotation(
                    uid=uid,
                    page_uid="p",
                    annotation_type="line",
                    position=[0, 0, 1, 1],
                    layer_uid=layer_uid,
                )
                for uid, layer_uid in (("a-none", None), ("a-blank", ""), ("a", "13"))
            ]
        )

    def leave_only_a_shared_annotation_layer(self, show):
        connection = self.bid.connection
        connection.execute("DELETE FROM BidLayers WHERE UID IN (3, 13)")
        if show is not None:
            connection.execute(
                "INSERT INTO BidLayers VALUES (3, NULL, 'Annotation', ?, 1, -1, -1)",
                (show,),
            )
        self.model.set_annotations(
            [
                annotation
                for annotation in self.model.get_all_annotations()
                if annotation.uid != "a"
            ]
        )
        merged = self.bid.read_service.read_bid_layers("bid.mdb", "7")
        self.model.stored_layer_names = {}
        self.data.set_bid_layer_visibility(merged)
        self.bid.sidebar.load_layers(merged)

    def open_plan(self):
        fixture = plan_view._TakeoffPlanViewOverlayRefreshFixture()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        view = fixture._make_plan_view()
        self.addCleanup(view.cleanup)
        self.show_page(view)
        return view

    def show_page(self, view):
        view._current_bid_page_uid = "p"
        view._current_page = self.page
        view._current_conditions = self.model.bid_conditions
        view._current_takeoffs = {t.uid: t for t in self.page.takeoffs}
        view._current_annotations = {
            a.uid: a for a in self.data.get_page_annotations("p")
        }
        view._hidden_layer_uids = self.data.get_hidden_layer_uids()
        for uid in (*view._current_takeoffs, *view._current_annotations):
            item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
            view._scene.addItem(item)
            view._register_uid_items(uid, [item])

    @staticmethod
    def on_plan(view):
        return {uid for uid, (item,) in view._uid_to_items.items() if item.isVisible()}

    def in_pdf(self):
        conditions = self.data.get_bid_conditions()
        return {
            takeoff.uid
            for takeoff in self.page.takeoffs
            if pdf_exporter._visible_condition(takeoff, conditions)
        } | {
            annotation.uid
            for annotation in self.data.get_page_annotations("p")
            if pdf_exporter.PDFExporter._is_annotation_exportable(
                annotation, "p", "line"
            )
        }

    def in_model_exports_and_3d(self):
        collected = self.data.collect_takeoffs_for_pages(["p"])
        return {takeoff.uid for takeoff in collected.takeoffs}

    def for_the_ai(self):
        case = McpAnswerCase()
        case.setUp()
        stored = self.bid._own_layers()
        layers = LayerSet(stored)
        case.data.bid_conditions = {
            uid: Condition(
                uid=uid, layer_uid=layer, layer_visible=is_layer_visible(stored, layer)
            )
            for uid, layer in LAYERS.items()
        }
        case.data.bid_takeoffs = self.page.takeoffs
        summaries = {
            uid: case.service.get_condition_summary("db-1", "bid-1", uid)
            for uid in LAYERS
        }
        shown = {uid for uid, row in summaries.items() if row.visible_takeoff_count}
        listed = case.service.list_takeoffs("db-1", "bid-1", visible_only=True)
        self.assertEqual({takeoff.uid for takeoff in listed}, shown)
        return shown | {
            annotation.uid
            for annotation in self.data.get_page_annotations("p")
            if layers.resolve_layer_or_default(
                annotation.layer_uid or None, "annotation"
            ).visible
        }

    def coordinate(self, view):
        coordinator = self.bid.coordinator
        coordinator.plan_view = view
        coordinator._update_plan_view = lambda _page_uid: self.show_page(view)
        coordinator._apply_layer_visibility_to_current_plan_view = (
            UIEventCoordinator._apply_layer_visibility_to_current_plan_view.__get__(
                coordinator
            )
        )
        return coordinator

    def test_hide_all_keeps_takeoffs_and_hides_annotations_without_a_layer(self):
        view = self.open_plan()
        coordinator = self.coordinate(view)
        annotations = {"a-none", "a-blank", "a"}
        for show, takeoffs in (
            (False, {"none", "blank", "unknown"}),
            (True, {*LAYERS}),
        ):
            shown = takeoffs | (annotations if show else set())
            with self.subTest(show=show):
                self.assertTrue(coordinator.update_all_layers_visibility_deferred(show))
                self.assertEqual(self.on_plan(view), shown)
                self.assertEqual(self.on_plan(self.open_plan()), shown)
                self.assertEqual(self.in_pdf(), shown)
                self.assertEqual(self.in_model_exports_and_3d(), takeoffs)
                self.assertEqual(self.for_the_ai(), shown)

    def test_annotations_without_a_layer_stay_when_the_bid_has_no_annotation_layer(
        self,
    ):
        annotations = {"a-none", "a-blank"}
        for shared in (None, -1):
            self.leave_only_a_shared_annotation_layer(shared)
            view = self.open_plan()
            coordinator = self.coordinate(view)
            for show, takeoffs in (
                (False, {"none", "blank", "unknown"}),
                (True, {*LAYERS}),
            ):
                shown = takeoffs | annotations
                with self.subTest(shared=shared, show=show):
                    self.assertTrue(
                        coordinator.update_all_layers_visibility_deferred(show)
                    )
                    self.assertEqual(self.on_plan(view), shown)
                    self.assertEqual(self.on_plan(self.open_plan()), shown)
                    self.assertEqual(self.in_pdf(), shown)
                    self.assertEqual(self.for_the_ai(), shown)

    def test_a_hidden_shared_annotation_layer_keeps_hiding_them_on_every_plan(self):
        self.leave_only_a_shared_annotation_layer(0)
        view = self.open_plan()
        coordinator = self.coordinate(view)
        for show, shown in (
            (False, {"none", "blank", "unknown"}),
            (True, {*LAYERS}),
        ):
            with self.subTest(show=show):
                self.assertTrue(coordinator.update_all_layers_visibility_deferred(show))
                self.assertEqual(self.on_plan(view), shown)
                self.assertEqual(self.on_plan(self.open_plan()), shown)
                self.assertEqual(self.in_pdf(), shown)

    def test_a_failed_hide_all_brings_back_only_what_it_hid(self):
        self.leave_only_a_shared_annotation_layer(-1)
        view = self.open_plan()
        coordinator = self.coordinate(view)
        self.assertTrue(coordinator.update_all_layers_visibility_deferred(False))
        coordinator._is_cleaning_up = False
        owner = self.data.get_bid(self.bid.ref)
        for show in (True, False):
            with self.subTest(show=show):
                self.assertTrue(
                    coordinator._project_layer_visibility_map_if_current(
                        self.bid.ref, owner, {"10": show}
                    )
                )
                self.assertLessEqual({"a-none", "a-blank"}, self.on_plan(view))
                self.assertEqual("walls" in self.on_plan(view), show)

    def load_a_shown_and_a_hidden_layer(self, shown, hidden):
        self.bid.connection.execute(
            "INSERT INTO BidLayers VALUES (11, 7, 'Doors', 0, 6, 0, 0)"
        )
        self.model.set_annotations(
            [
                *self.model.get_all_annotations(),
                *(
                    BidAnnotation(
                        uid=uid,
                        page_uid="p",
                        annotation_type="line",
                        position=[0, 0, 1, 1],
                        layer_uid=layer_uid,
                    )
                    for uid, layer_uid in (*shown.items(), *hidden.items())
                ),
            ]
        )
        merged = self.bid.read_service.read_bid_layers("bid.mdb", "7")
        self.model.stored_layer_names = {}
        self.data.set_bid_layer_visibility(merged)
        self.bid.sidebar.load_layers(merged)

    def save_later(self, coordinator, ending, left_out=()):
        service = FakeProjectWriteService()
        service.fail_methods.add("update_all_layers_show")
        service.queue_sql_settings = isinstance(ending, MutationOutcomeStatus)
        service.expected_deferred_write_blocked = ending == "locked"
        persistence = DeferredPersistenceManager(service, None)
        self.addCleanup(persistence.deleteLater)
        coordinator._deferred_persistence = persistence
        coordinator._is_cleaning_up = False

        def save():
            persistence.flush()
            for callback in service.queued_setting_callbacks:
                callback(
                    QueuedMutationResult(
                        database_id="bid.mdb",
                        runtime_generation=1,
                        operation_id=str(uuid.uuid4()),
                        outcome_status=ending,
                        authoritative_result=AuthoritativeMutationResult(
                            left_out_resources=tuple(
                                ResourceRef("layer", uid) for uid in left_out
                            )
                        ),
                    )
                )

        return save

    def test_a_failed_hide_or_show_all_shows_every_layer_as_it_is_stored(self):
        shown = {"a-walls": "10", "a-image": "1", "a-unknown": "999"}
        hidden = {"a-doors": "11", "a-default": "2"}
        for annotation_layer, show, ending in product(
            ("own", None, -1, 0),
            (False, True),
            ("refused", "locked", MutationOutcomeStatus.REJECTED),
        ):
            with self.subTest(
                annotation_layer=annotation_layer, show=show, ending=ending
            ):
                self.setUp()
                if annotation_layer != "own":
                    self.leave_only_a_shared_annotation_layer(annotation_layer)
                self.load_a_shown_and_a_hidden_layer(shown, hidden)
                view = self.open_plan()
                coordinator = self.coordinate(view)
                save = self.save_later(coordinator, ending)
                stored = self.in_pdf()
                self.assertLessEqual({*shown}, stored)
                self.assertFalse({*hidden} & stored)
                self.assertEqual(self.on_plan(view), stored)
                self.assertTrue(coordinator.update_all_layers_visibility_deferred(show))
                self.assertNotEqual(self.on_plan(view), stored)
                save()
                self.assertEqual(self.on_plan(view), stored)
                self.assertEqual(self.on_plan(self.open_plan()), stored)
                self.assertEqual(self.in_pdf(), stored)

    def test_a_layer_left_out_of_hide_or_show_all_keeps_its_state_on_the_plan(self):
        for show, left_out, kept in ((False, "10", "a-walls"), (True, "11", "a-doors")):
            with self.subTest(show=show):
                self.setUp()
                self.load_a_shown_and_a_hidden_layer(
                    {"a-walls": "10"}, {"a-doors": "11"}
                )
                self.data.update_layer_visibility("13", not show)
                self.bid.sidebar.set_layer_visible("13", not show)
                view = self.open_plan()
                coordinator = self.coordinate(view)
                save = self.save_later(
                    coordinator, MutationOutcomeStatus.COMMITTED, (left_out,)
                )
                self.assertTrue(coordinator.update_all_layers_visibility_deferred(show))
                save()
                self.assertEqual(kept in self.on_plan(view), not show)
                self.assertEqual("a" in self.on_plan(view), show)
                self.assertEqual(self.on_plan(self.open_plan()), self.on_plan(view))
                self.assertEqual(self.in_pdf(), self.on_plan(view))

    def test_hide_all_reaches_an_annotation_the_plan_holds_as_its_own_copy(self):
        for own_layer in (True, False):
            if not own_layer:
                self.leave_only_a_shared_annotation_layer(-1)
            view = self.open_plan()
            view._current_annotations = deepcopy(view._current_annotations)
            coordinator = self.coordinate(view)
            for show in (False, True):
                with self.subTest(own_layer=own_layer, show=show):
                    self.assertTrue(
                        coordinator.update_all_layers_visibility_deferred(show)
                    )
                    self.assertEqual(
                        "a-none" in self.on_plan(view), show or not own_layer
                    )


class FailedHideAllInTwoWindowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open_windows(self, *, annotation_layer):
        seeded = real_window_support.seed_bid

        def seed_a_shown_and_a_hidden_layer(folder, **options):
            bid = seeded(folder, **options)
            connections = access.MdbConnectionManager()
            try:
                writer = access.MdbWriter(connections)
                (note_uid,) = writer.insert_annotations(
                    str(bid.db),
                    bid.bid_uid,
                    [
                        InsertAnnotationSpec(
                            page_uid=bid.pages[0],
                            annotation_type=ANNOTATION_TYPE_RECT,
                            position=[300.0, 200.0, 360.0, 240.0],
                            color="#FF0000",
                            width=2.0,
                        )
                    ],
                )
            finally:
                connections.close()
            connection = access._connect_mdb(bid.db)
            try:
                cursor = connection.cursor()
                for name, new_name, show, condition in (
                    ("Image", "Slabs", -1, "Existing slab"),
                    ("Default", "Walls", 0, "Wall"),
                ):
                    cursor.execute(
                        "UPDATE [BidLayers] SET [Name] = ?, [Show] = ? "
                        "WHERE [Name] = ? AND [BidUID] = ?",
                        new_name,
                        show,
                        name,
                        int(bid.bid_uid),
                    )
                    cursor.execute(
                        "SELECT [UID] FROM [BidLayers] WHERE [Name] = ?", new_name
                    )
                    layer_uid = cursor.fetchone()[0]
                    cursor.execute(
                        "UPDATE [BidConditions] SET [BidLayerUID] = ? WHERE [Name] = ?",
                        layer_uid,
                        condition,
                    )
                cursor.execute(
                    "UPDATE [BidAnnotationRects] SET [BidLayerUID] = ? WHERE [UID] = ?",
                    layer_uid,
                    int(note_uid),
                )
                if not annotation_layer:
                    cursor.execute(
                        "DELETE FROM [BidLayers] "
                        "WHERE [Name] = 'Annotation' AND [BidUID] = ?",
                        int(bid.bid_uid),
                    )
                connection.commit()
            finally:
                connection.close()
            return bid

        with patch.object(
            real_window_support, "seed_bid", seed_a_shown_and_a_hidden_layer
        ):
            real = RealWindow(self)
        plans = [real.plan]
        for action, manager in (
            (
                real.window._annotation_window_action,
                real.window._annotation_view_manager,
            ),
            (real.window._view_window_action, real.window._view_window_manager),
        ):
            action.trigger()
            pump(1.5)
            plans.append(manager.get_window().plan_view)
        return real, plans

    @staticmethod
    def on_plan(plan):
        return {
            uid
            for uid, items in plan._uid_to_items.items()
            if items and all(item.isVisible() for item in items)
        }

    def assert_failed_saves_change_no_window(self, *, annotation_layer):
        real, plans = self.open_windows(annotation_layer=annotation_layer)
        coordinator = real.window.handlers.ui_event
        takeoffs = real.seeded.takeoffs
        stored = {
            takeoffs["area_p1"],
            takeoffs["area_p1_other"],
            f"{real.seeded.annotations[0]}_rect",
        }
        self.assertEqual([self.on_plan(plan) for plan in plans], [stored] * 3)
        for show in (False, True):
            with (
                self.subTest(show=show),
                patch.object(
                    coordinator._project_write_service,
                    "update_all_layers_show",
                    return_value=False,
                ) as save,
            ):
                self.assertTrue(coordinator.update_all_layers_visibility_deferred(show))
                for plan in plans:
                    self.assertNotEqual(self.on_plan(plan), stored)
                coordinator._deferred_persistence.flush()
                save.assert_called_once()
                pump(0.3)
                self.assertEqual([self.on_plan(plan) for plan in plans], [stored] * 3)
                exported = [
                    annotation.uid
                    for annotation in coordinator.project_data.get_page_annotations(
                        real.seeded.pages[0]
                    )
                    if pdf_exporter.PDFExporter._is_annotation_exportable(
                        annotation, real.seeded.pages[0], ANNOTATION_TYPE_RECT
                    )
                ]
                self.assertEqual(exported, real.seeded.annotations)

    @in_access_child
    def test_every_window_keeps_the_stored_layers(self):
        self.assert_failed_saves_change_no_window(annotation_layer=True)

    @in_access_child
    def test_every_window_keeps_the_stored_layers_without_an_annotation_layer(self):
        self.assert_failed_saves_change_no_window(annotation_layer=False)


if __name__ == "__main__":
    unittest.main()
