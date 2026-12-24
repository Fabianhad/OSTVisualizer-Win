import importlib
import math
import unittest
from dataclasses import replace
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication

import tests.presentation.components.plan_view.test_view as view_fixtures
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.infrastructure.database.annotation_storage import (
    ANNOTATION_TABLE_BY_TYPE,
)
from ost_visualizer.infrastructure.mdb.components.serialization import (
    parse_position_storage,
    serialize_position_for_table,
)
from ost_visualizer.presentation.components.plan_view.components.geometry_utils import (
    rotate_points_around,
)
from ost_visualizer.presentation.components.plan_view.components.input_handler import (
    _rotate_annotation,
)
from ost_visualizer.presentation.utils.annotation_paste import (
    translate_annotation_position,
)
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_item_renderer import (
    AnnotationItemRenderer,
)
from ost_visualizer.presentation.visualization.pdf.renderers.takeoff_renderer import (
    TakeoffRenderer,
)
from tests.integration.annotations.family_support import (
    AnnotationFamilyGeometry as _family_support_AnnotationFamilyGeometry,
)


class TextAnnotationNativeLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.errors = []
        hook = patch(
            "sys.excepthook", side_effect=lambda *args: self.errors.append(args)
        )
        hook.start()
        self.addCleanup(hook.stop)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        fixture = view_fixtures.TakeoffPlanViewOverlayRefreshTests()
        self.addCleanup(fixture.doCleanups)
        self.view = fixture._make_plan_view()
        self.annotation, self.item = fixture._add_text_annotation(
            self.view, text="Before", page_uid="p1"
        )
        self.changes = []
        self.view.annotation_text_properties_flushed.connect(self.changes.extend)

    def test_rotated_text_resize_preview_matches_the_saved_box(self):
        self.annotation.position = [10, 10, 80, 24, math.pi / 2]
        self.item.setRotation(90)
        self.view._snap_increments = 1
        self.view._drag_handle_index = 2
        resized = self.view._compute_ann_resize(
            self.annotation, list(self.annotation.position), 0, 10, 2, 4
        )
        self.view.update_drag_handle_positions(resized, "a1", 0, 10)
        for actual, expected in zip(
            resized, [10, 15, 90, 24, math.pi / 2], strict=True
        ):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(self.item.rotation(), 90.0)


class AnnotationDragPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def make_view(self):
        fixtures = importlib.import_module(
            "tests.presentation.components.plan_view.test_view"
        )

        fixture = fixtures.TakeoffPlanViewOverlayRefreshTests()
        self.addCleanup(fixture.doCleanups)
        return fixture._make_plan_view()

    def test_ink_body_preview_uses_snapped_candidate_not_raw_mouse_delta(self):

        for rotation in (0, 90, 180, 270):
            for prefix in ([], [math.pi / 7]):
                with self.subTest(rotation=rotation, prefix=prefix):
                    view = self.make_view()
                    cs = view._scene_builder.get_coordinate_system()
                    view._snap_increments = 1.0
                    annotation = BidAnnotation(
                        "ink",
                        "ink",
                        page_uid="p1",
                        position=[*prefix, 10.0, 10.0, 20.0, 20.0, 30.0, 10.0],
                    )
                    rendered, _ = AnnotationItemRenderer(
                        cs
                    ).create_all_annotation_items([("ink", annotation)])
                    item = rendered[0][0]
                    view._scene.addItem(item)
                    transform = QTransform().rotate(rotation)
                    view._current_page_transform = lambda *, transform=transform: (
                        transform
                    )
                    item.setTransform(transform)
                    view._current_annotations = {"ink": annotation}
                    view._uid_to_items = {"ink": [item]}
                    view._drag_orig_position = list(annotation.position)
                    view._drag_handle_index = -1
                    view._drag_item_orig_positions = {id(item): item.pos()}
                    candidate = view._compute_ink_drag_position(
                        annotation.position, 0.6, 0.0
                    )
                    raw = view.ost_to_scene_delta(0.6, 0.0)
                    expected = view.ost_to_scene_delta(1.0, 0.0)
                    view.update_drag_handle_positions(candidate, "ink", *raw)
                    self.assertAlmostEqual(item.pos().x(), expected[0])
                    self.assertAlmostEqual(item.pos().y(), expected[1])
                    self.assertEqual(view._drag_last_valid_new_pos, candidate)

    def test_rotated_oval_resize_preview_equals_reconstructed_geometry(self):

        view = self.make_view()
        cs = view._scene_builder.get_coordinate_system()
        annotation = BidAnnotation(
            "oval", "oval", page_uid="p1", position=[10.0, 10.0, 50.0, 30.0]
        )
        annotation.position = _rotate_annotation(
            annotation, annotation.position, 45.0, 30.0, 20.0
        )
        renderer = AnnotationItemRenderer(cs)
        rendered, _ = renderer.create_all_annotation_items([("oval", annotation)])
        item = rendered[0][0]
        view._scene.addItem(item)
        view._current_annotations = {"oval": annotation}
        view._uid_to_items = {"oval": [item]}
        self.assertAlmostEqual(item.rotation(), 45.0)
        view._snap_increments = 1.0
        view._drag_handle_index = 2
        old = list(annotation.position)
        side = 10.0 / math.sqrt(2.0)
        candidate = view._compute_ann_resize(annotation, list(old), -side, side, 2, 4)
        # The mouse moves 10 units along the short side of the turned 40x20 box:
        # the first diagonal corner stays and the other one follows the mouse.
        expected = [old[0], old[1], old[2] - side, old[3] + side, old[4]]
        self.assertEqual(len(candidate), 5)
        for actual, wanted in zip(candidate, expected, strict=True):
            self.assertAlmostEqual(actual, wanted)
        view.update_drag_handle_positions(candidate, "oval", 0.0, 10.0)
        reconstructed = BidAnnotation("oval", "oval", position=candidate)
        after, _ = renderer.create_all_annotation_items([("oval", reconstructed)])
        self.assertAlmostEqual(item.rotation(), 45.0)
        shown = item.mapToScene(item.path())
        fresh = after[0][0].mapToScene(after[0][0].path())
        self.assertEqual(shown.elementCount(), fresh.elementCount())
        for index in range(shown.elementCount()):
            for axis in ("x", "y"):
                self.assertAlmostEqual(
                    getattr(shown.elementAt(index), axis),
                    getattr(fresh.elementAt(index), axis),
                )

    def test_successive_body_previews_do_not_lag_one_mouse_event(self):

        for kind in (
            "text",
            "rect",
            "oval",
            "highlight",
            "polygon",
            "cloud",
            "namedview",
            "hotlink",
        ):
            with self.subTest(kind=kind):
                view = self.make_view()
                cs = view._scene_builder.get_coordinate_system()
                ann = BidAnnotation(
                    "a",
                    kind,
                    page_uid="p1",
                    position=list(
                        _family_support_AnnotationFamilyGeometry.POSITIONS[kind]
                    ),
                    properties={"Text": "Example"},
                )
                rendered, _ = AnnotationItemRenderer(cs).create_all_annotation_items(
                    [("a", ann)]
                )
                self.assertTrue(rendered)
                items = [item for item, _ in rendered]
                for item in items:
                    view._scene.addItem(item)
                view._current_annotations = {"a": ann}
                view._uid_to_items = {"a": items}
                view._drag_orig_position = list(ann.position)
                view._drag_handle_index = -1
                origins = {id(item): item.pos() for item in items}
                view._drag_item_orig_positions = origins
                view._drag_last_valid_new_pos = list(ann.position)
                for delta in (1.0, 2.0, 0.0):
                    candidate = translate_annotation_position(ann, delta, 0.0)
                    view.update_drag_handle_positions(
                        candidate, "a", *view.ost_to_scene_delta(delta, 0.0)
                    )
                    expected = QtCore.QPointF(*view.ost_to_scene_delta(delta, 0.0))
                    for item in items:
                        self.assertEqual(item.pos(), origins[id(item)] + expected)
                    self.assertEqual(view._drag_last_valid_new_pos, candidate)

    def test_body_preview_of_boxed_and_polygon_kinds_uses_snapped_candidate(self):

        for kind in (
            "text",
            "rect",
            "oval",
            "highlight",
            "polygon",
            "cloud",
            "namedview",
            "hotlink",
        ):
            with self.subTest(kind=kind):
                view = self.make_view()
                cs = view._scene_builder.get_coordinate_system()
                view._snap_increments = 1.0
                ann = BidAnnotation(
                    "a",
                    kind,
                    page_uid="p1",
                    position=list(
                        _family_support_AnnotationFamilyGeometry.POSITIONS[kind]
                    ),
                    properties={"Text": "Example"},
                )
                rendered, _ = AnnotationItemRenderer(cs).create_all_annotation_items(
                    [("a", ann)]
                )
                items = [item for item, _ in rendered]
                self.assertTrue(items)
                for item in items:
                    view._scene.addItem(item)
                view._current_annotations = {"a": ann}
                view._uid_to_items = {"a": items}
                view._drag_orig_position = list(ann.position)
                view._drag_handle_index = -1
                origins = {id(item): item.pos() for item in items}
                view._drag_item_orig_positions = origins
                # The mouse moved 0.6 units; the snapped candidate moved 1.0.
                candidate = translate_annotation_position(ann, 1.0, 0.0)
                raw = view.ost_to_scene_delta(0.6, 0.0)
                snapped = QtCore.QPointF(*view.ost_to_scene_delta(1.0, 0.0))
                self.assertNotAlmostEqual(raw[0], snapped.x())
                view.update_drag_handle_positions(candidate, "a", *raw)
                for item in items:
                    self.assertAlmostEqual(
                        item.pos().x(), origins[id(item)].x() + snapped.x()
                    )
                    self.assertAlmostEqual(
                        item.pos().y(), origins[id(item)].y() + snapped.y()
                    )


class TurnedNoteResizeWorkflowTests(unittest.TestCase):
    NOTE = (900.0, 500.0, 120.0, 40.0, math.radians(37.0))
    PAGES = (
        {},
        {"rotation": 90},
        {"rotation": 180, "flip_x": True},
        {"rotation": 270, "flip_x": True},
    )

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _gestures(self):
        fixtures = importlib.import_module(
            "tests.presentation.components.plan_view.components.test_input_handler"
        )
        gestures = fixtures.LoadedViewZoomAndPanTests()
        gestures.app = self.app
        self.addCleanup(gestures.doCleanups)
        return gestures

    def _note(self):
        return BidAnnotation(
            "a1",
            "text",
            "p1",
            position=list(self.NOTE),
            properties={"Text": "Before", "FontSize": 12},
        )

    def _show_note(self, view, page):
        self._show_mark(view, page, self._note())

    def _show_mark(self, view, page, mark):
        view.load_page(page, [], {}, {}, annotations=[mark])
        self.app.processEvents()
        view._apply_zoom(0.5 / view.transform().m11())
        view.centerOn(view._ost_to_scene_pos(*self.NOTE[:2]))

    def _resize(self, gestures, view):
        view.set_selected_uids({next(iter(view._current_annotations))})
        start = view.mapFromScene(view._handle_infos[2].item.pos())
        opposite = view._handle_infos[0].item.pos()
        gestures._drag(view, start, 16, 9)
        moved = view._handle_infos[0].item.pos() - opposite
        self.assertAlmostEqual(moved.x(), 0.0, places=6)
        self.assertAlmostEqual(moved.y(), 0.0, places=6)

    def test_undo_and_redo_give_exactly_the_old_and_the_new_box(self):
        history = importlib.import_module(
            "tests.integration.history.test_annotation_lifetimes"
        )
        for sql in (False, True):
            for options in self.PAGES:
                with self.subTest(sql=sql, page=options):
                    gestures = self._gestures()
                    view = gestures._loaded_view()
                    self._show_note(view, replace(view._current_page, **options))
                    self._resize(gestures, view)
                    ((_takeoffs, changes),) = gestures.saved
                    fixture = history.TextAnnotationHistoryTests()
                    handler, data, _writer, write, undo = fixture.make_handler(sql)
                    (note,) = data.annotations
                    note.position = list(self.NOTE)

                    def completed(write=write, data=data, sql=sql, fixture=fixture):
                        if sql:
                            fixture.complete_edit("position", data, write)

                    handler.on_positions_flushed([], changes)
                    completed()
                    resized = list(note.position)
                    self.assertEqual(resized, changes[0][3])
                    self.assertNotEqual(resized[2:4], list(self.NOTE[2:4]))
                    self.assertEqual(resized[4], self.NOTE[4])
                    for _cycle in range(2):
                        undo.undo()
                        completed()
                        self.assertEqual(note.position, list(self.NOTE))
                        undo.redo()
                        completed()
                        self.assertEqual(note.position, resized)

    def _detached_view(self):
        contract = importlib.import_module(
            "tests.integration.annotations.test_detached_edit_contract"
        )
        saved = []
        opener = contract.DetachedInlineEditContractTests()
        self.addCleanup(opener.doCleanups)
        coordinates = OSTCoordinateSystem()
        renderers = SimpleNamespace(
            rendering_service=contract.FakeRenderingService(),
            load_coordinator=contract.FakeLoadCoordinator(),
            takeoff_renderer=TakeoffRenderer(coordinates, contract.FakeColorService()),
            annotation_renderer=AnnotationItemRenderer(coordinates),
            linear_geometry=contract.FakeLinearGeometry(),
            prefetch_coordinator=None,
        )
        with patch.object(contract, "_renderers", lambda r=renderers: r):
            window = opener._open_window(
                contract.AnnotationViewWindow,
                annotation_write_coordinator=SimpleNamespace(),
            )
        window.set_access_state(contract._all_access_granted())
        view = window.plan_view
        view.positions_flushed.connect(
            lambda _takeoffs, changes, saved=saved: saved.extend(changes)
        )
        window.resize(1000, 800)
        window.show()
        return view, saved

    TURNED_BOXES: ClassVar[dict[str, list[float]]] = {
        "oval": [840.0, 480.0, 960.0, 520.0],
        "rect": [960.0, 520.0, 840.0, 480.0, 960.0, 480.0, 840.0, 520.0],
        "highlight": [960.0, 520.0, 840.0, 480.0, 960.0, 480.0, 840.0, 520.0],
    }

    def _turned_box(self, kind):
        turned = rotate_points_around(self.TURNED_BOXES[kind], 37.0, 900.0, 500.0)
        return BidAnnotation(
            "a1", kind, "p1", position=[*turned, math.radians(37.0)], width=2.0
        )

    def test_undo_and_the_stored_text_give_the_turned_box_back(self):
        history = importlib.import_module(
            "tests.integration.history.test_annotation_lifetimes"
        )
        for kind in self.TURNED_BOXES:
            for sql in (False, True):
                with self.subTest(kind=kind, sql=sql):
                    gestures = self._gestures()
                    view = gestures._loaded_view()
                    page = replace(view._current_page, rotation=90, flip_x=True)
                    box = self._turned_box(kind)
                    old = list(box.position)
                    self._show_mark(view, page, box)
                    self._resize(gestures, view)
                    ((_takeoffs, changes),) = gestures.saved
                    resized = list(changes[0][3])
                    self.assertEqual(resized[-1], old[-1])
                    self.assertNotEqual(resized[:4], old[:4])
                    fixture = history.TextAnnotationHistoryTests()
                    handler, data, _writer, write, undo = fixture.make_handler(sql)
                    (mark,) = data.annotations
                    mark.annotation_type = kind
                    mark.position = list(old)

                    def completed(write=write, data=data, sql=sql, fixture=fixture):
                        if sql:
                            fixture.complete_edit("position", data, write)

                    handler.on_positions_flushed([], changes)
                    completed()
                    self.assertEqual(mark.position, resized)
                    undo.undo()
                    completed()
                    self.assertEqual(mark.position, old)
                    undo.redo()
                    completed()
                    self.assertEqual(mark.position, resized)
                    stored = serialize_position_for_table(
                        ANNOTATION_TABLE_BY_TYPE[kind], resized
                    )
                    for value in (stored, stored.decode()):
                        self.assertEqual(parse_position_storage(value), resized)

    def test_a_detached_window_resizes_every_turned_box_from_its_opposite_corner(self):
        for kind in self.TURNED_BOXES:
            for options in self.PAGES:
                with self.subTest(kind=kind, page=options):
                    view, saved = self._detached_view()
                    gestures = self._gestures()
                    box = self._turned_box(kind)
                    old = list(box.position)
                    self._show_mark(view, replace(gestures._page(), **options), box)
                    self._resize(gestures, view)
                    ((_uid, _kind, before, after),) = saved
                    self.assertEqual(before, old)
                    self.assertEqual(after[-1], old[-1])
                    self.assertNotEqual(after[:4], old[:4])

    def test_a_detached_window_saves_the_turned_box(self):
        for options in self.PAGES:
            with self.subTest(page=options):
                view, saved = self._detached_view()
                gestures = self._gestures()
                self._show_note(view, replace(gestures._page(), **options))
                self._resize(gestures, view)
                ((_uid, _kind, before, after),) = saved
                self.assertEqual(before, list(self.NOTE))
                self.assertNotEqual(after[2:4], before[2:4])
                self.assertEqual(after[4], self.NOTE[4])

    def test_a_detached_window_moves_the_rectangle_corner_under_the_mouse(self):
        for options in self.PAGES:
            for order in ((2, 0, 1, 3), (0, 1, 2, 3)):
                with self.subTest(page=options, order=order):
                    view, saved = self._detached_view()
                    gestures = self._gestures()
                    corners = ((840, 480), (960, 480), (960, 520), (840, 520))
                    stored = [float(value) for i in order for value in corners[i]]
                    self._show_mark(
                        view,
                        replace(gestures._page(), **options),
                        BidAnnotation("a1", "rect", "p1", position=[*stored, 0.0]),
                    )
                    self._resize(gestures, view)
                    ((_uid, _kind, _before, after),) = saved
                    places = {
                        corner: tuple(after[2 * i : 2 * i + 2])
                        for i, corner in enumerate(order)
                    }
                    self.assertEqual(places[0], corners[0])
                    self.assertNotEqual(places[2][0], corners[2][0])
                    self.assertNotEqual(places[2][1], corners[2][1])
