import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QGraphicsRectItem

from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.layer import LayerSet, is_layer_visible
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.visualization.exporters import pdf_exporter
from tests.application.services.test_mcp_read_service import McpAnswerCase
from tests.integration.visibility import test_hide_all_shared_layers as hide_all
from tests.presentation.components.plan_view import test_view as plan_view

LAYERS = {"walls": "10", "none": None, "blank": "", "unknown": "999"}


class HideAllWithoutALayerTests(unittest.TestCase):
    """Answer 109 on every surface: takeoffs whose condition has no layer stay,
    annotations without a layer are hidden with the bid's own Annotation layer."""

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

    def open_plan(self):
        fixture = plan_view._TakeoffPlanViewOverlayRefreshFixture()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        view = fixture._make_plan_view()
        self.addCleanup(view.cleanup)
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
        return view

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

    def test_hide_all_keeps_takeoffs_and_hides_annotations_without_a_layer(self):
        view = self.open_plan()
        coordinator = self.bid.coordinator
        coordinator.plan_view = view
        coordinator._apply_layer_visibility_to_current_plan_view = (
            UIEventCoordinator._apply_layer_visibility_to_current_plan_view.__get__(
                coordinator
            )
        )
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


if __name__ == "__main__":
    unittest.main()
