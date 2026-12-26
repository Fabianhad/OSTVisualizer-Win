import dataclasses
import math
import os
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from PySide6 import QtCore
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QHelpEvent,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
)
from shiboken6 import delete

import tests.presentation.components.plan_view.components.test_input_handler as input_fixtures
from ost_visualizer.application.dtos.hotlink_dto import HotlinkDto
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_POLYGON,
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.components.plan_view.components import (
    selection_manager as selection_manager_module,
)
from ost_visualizer.presentation.components.plan_view.components.geometry_utils import (
    cursor_for_direction,
    resize_cursor_for_edge,
)
from ost_visualizer.presentation.components.plan_view.components.graphics_items import (
    ClippedTextGraphicsItem,
)
from ost_visualizer.presentation.components.plan_view.components.input_handler import (
    InputHandlerMixin,
)
from ost_visualizer.presentation.components.plan_view.components.selection_manager import (
    SelectionManagerMixin,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.modes.cursor import (
    CURSOR_MODE_PAN,
    CURSOR_MODE_PLACE,
    CURSOR_MODE_SELECT,
)
from ost_visualizer.presentation.scene.plan_view_z_order import (
    PAPER_HIGHLIGHT_Z,
    TAKEOFF_BODY_Z,
)
from tests.presentation.components.plan_view.components.interaction_support import (
    AREA_CP_HOLE_ORIGINAL_POSITION as _interaction_support_AREA_CP_HOLE_ORIGINAL_POSITION,
    AREA_CP_ORIGINAL_POSITION as _interaction_support_AREA_CP_ORIGINAL_POSITION,
    FakeCursorViewport as _interaction_support_FakeCursorViewport,
    FakeItem as _interaction_support_FakeItem,
    FakeMouseEvent as _interaction_support_FakeMouseEvent,
    FakeSceneBuilder as _interaction_support_FakeSceneBuilder,
    FakeSignal as _interaction_support_FakeSignal,
    InputHandlerHarness as _interaction_support_InputHandlerHarness,
    _app as _interaction_support__app,
    _FakeSignal as _interaction_support__FakeSignal,
)
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeColorService,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakeRenderingService,
    FakeTakeoffRenderer,
)
from tests.presentation.visualization.exporters.oval_support import (
    _rotated_oval_position as _oval_support__rotated_oval_position,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FakeCoordinateSystem:
    def update_page_info(self, _page_info):
        pass

    def transform_vertices_to_2d(self, values):
        return list(values)

    def transform_to_2d(self, x, y):
        return x, y

    def pdf_points_to_screen_pixels(self, value):
        return value

    def ost_to_screen_pixels(self, value):
        return value


class _SelectionHarness(SelectionManagerMixin):
    def __init__(self, scene, takeoffs, annotations, conditions):
        self._scene = scene
        self._current_takeoffs = takeoffs
        self._current_annotations = annotations
        self._current_conditions = conditions
        self._hidden_layer_uids = set()
        self._annotation_only_selection = False
        self._uid_to_items = {}
        self._pending_mutation_uids = set()

    def transform(self):
        return SimpleNamespace(m11=lambda: 1.0)


class SelectionManagerZOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_hidden_layer_linear_annotation_is_not_geometrically_selectable(self):
        annotation = BidAnnotation(
            uid="line-1",
            annotation_type="line",
            page_uid="page-1",
            layer_uid="hidden",
            position=[0.0, 0.0, 100.0, 0.0],
        )
        selection = _SelectionHarness(
            QGraphicsScene(),
            takeoffs={},
            annotations={"line-1": annotation},
            conditions={},
        )
        selection._hidden_layer_uids = {"hidden"}

        def get_coordinate_system():
            return FakeCoordinateSystem()

        selection._scene_builder = SimpleNamespace(
            get_coordinate_system=get_coordinate_system
        )
        selection._current_page_transform = lambda: None
        self.assertIsNone(selection.find_linear_annotation_near(QPointF(50.0, 0.0)))
        selection._hidden_layer_uids = {"other"}
        self.assertEqual(
            selection.find_linear_annotation_near(QPointF(50.0, 0.0)), "line-1"
        )

    def test_hidden_layer_text_annotation_is_not_hit_testable(self):
        annotation = BidAnnotation(
            uid="text-1",
            annotation_type="text",
            page_uid="page-1",
            layer_uid="hidden",
            position=[0.0, 0.0, 100.0, 30.0],
            properties={"Text": "Hidden note"},
        )
        scene = QGraphicsScene()
        item = QGraphicsTextItem("Hidden note")
        item.setData(0, annotation.uid)
        scene.addItem(item)
        selection = _SelectionHarness(
            scene,
            takeoffs={},
            annotations={annotation.uid: annotation},
            conditions={},
        )
        selection._hidden_layer_uids = {"hidden"}
        selection._uid_to_items = {annotation.uid: [item]}
        self.assertIsNone(selection.find_text_annotation_at(QPointF(1.0, 1.0)))
        selection._hidden_layer_uids = {"other"}
        self.assertEqual(
            selection.find_text_annotation_at(QPointF(1.0, 1.0)), annotation.uid
        )

    def test_hidden_layer_hotlink_annotation_is_not_hit_testable(self):
        annotation = BidAnnotation(
            uid="hotlink-1",
            annotation_type="hotlink",
            page_uid="page-1",
            layer_uid="hidden",
            position=[10.0, 10.0, 5.0],
        )
        scene = QGraphicsScene()
        item = QGraphicsRectItem(5.0, 5.0, 10.0, 10.0)
        item.setData(0, annotation.uid)
        scene.addItem(item)
        link = HotlinkDto(
            uid=annotation.uid,
            bid_page_uid="page-1",
            target_view_uid="view-1",
            center_x=10.0,
            center_y=10.0,
            radius=5.0,
        )
        selection = _SelectionHarness(
            scene,
            takeoffs={},
            annotations={annotation.uid: annotation},
            conditions={},
        )
        selection._hidden_layer_uids = {"hidden"}
        selection._hotlink_items = [(item, link)]
        self.assertIsNone(selection.find_hotlink_at(QPointF(10.0, 10.0)))
        selection._hidden_layer_uids = {"other"}
        self.assertIs(selection.find_hotlink_at(QPointF(10.0, 10.0)), link)

    def test_annotation_hit_order_still_prefers_lowered_highlight_over_takeoff(self):
        scene = QGraphicsScene()
        takeoff_item = QGraphicsRectItem(QRectF(0.0, 0.0, 20.0, 20.0))
        takeoff_item.setData(0, "t1")
        takeoff_item.setZValue(TAKEOFF_BODY_Z)
        scene.addItem(takeoff_item)
        highlight_item = QGraphicsRectItem(QRectF(0.0, 0.0, 20.0, 20.0))
        highlight_item.setData(0, "h1")
        highlight_item.setZValue(PAPER_HIGHLIGHT_Z)
        scene.addItem(highlight_item)
        harness = _SelectionHarness(
            scene=scene,
            takeoffs={"t1": Takeoff(uid="t1", condition_uid="c1")},
            annotations={
                "h1": BidAnnotation(
                    uid="h1",
                    annotation_type="highlight",
                    page_uid="p1",
                    position=[0.0, 0.0, 20.0, 20.0],
                )
            },
            conditions={"c1": Condition(uid="c1", condition_type=Condition.TYPE_AREA)},
        )
        self.assertEqual(harness.find_takeoffs_at(QPointF(10.0, 10.0)), ["h1", "t1"])
        self.assertEqual(harness.find_takeoff_at(QPointF(10.0, 10.0)), "h1")

    def test_find_takeoffs_at_excludes_hidden_layer_and_pending_items(self):
        scene = QGraphicsScene()
        takeoffs = {}
        for z_value, uid, condition_uid in (
            (0.5, "visible", "c-visible"),
            (0.6, "hidden", "c-hidden"),
            (0.7, "pending", "c-visible"),
        ):
            item = QGraphicsRectItem(QRectF(0.0, 0.0, 20.0, 20.0))
            item.setData(0, uid)
            item.setZValue(z_value)
            scene.addItem(item)
            takeoffs[uid] = Takeoff(uid=uid, condition_uid=condition_uid)
        harness = _SelectionHarness(
            scene=scene,
            takeoffs=takeoffs,
            annotations={},
            conditions={
                "c-visible": Condition(
                    uid="c-visible",
                    condition_type=Condition.TYPE_AREA,
                    layer_visible=True,
                ),
                "c-hidden": Condition(
                    uid="c-hidden",
                    condition_type=Condition.TYPE_AREA,
                    layer_visible=False,
                ),
            },
        )
        harness._pending_mutation_uids = {"pending"}
        self.assertEqual(harness.find_takeoffs_at(QPointF(10.0, 10.0)), ["visible"])


class OvalSelectionHandleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_selection_handles_use_the_same_canonical_rotated_geometry(self):
        annotation = BidAnnotation(
            uid="oval",
            annotation_type="oval",
            position=_oval_support__rotated_oval_position(
                200.0, 150.0, 120.0, 40.0, 30.0
            ),
        )
        actual = SelectionManagerMixin._get_ann_corners_ost(annotation)
        angle = math.radians(30.0)
        expected = []
        for dx, dy in ((-60.0, -20.0), (60.0, -20.0), (60.0, 20.0), (-60.0, 20.0)):
            expected.extend(
                [
                    200.0 + dx * math.cos(angle) - dy * math.sin(angle),
                    150.0 + dx * math.sin(angle) + dy * math.cos(angle),
                ]
            )
        self.assertEqual(len(actual), len(expected))
        for actual_value, expected_value in zip(actual, expected, strict=False):
            self.assertAlmostEqual(actual_value, expected_value)


class CtrlDragTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _interaction_support__app()

    def _make_view(self, selected_uids=None):
        view = _interaction_support_InputHandlerHarness()
        view._scene_builder = _interaction_support_FakeSceneBuilder()
        view._current_bid_ref = None
        view._current_page = None
        view._cursor_mode = "select"
        view._selection_enabled = True
        view._ctrl_held = False
        view._use_full_window_crosshairs = False
        view._zoom_press_ctrl = False
        view._select_band_origin = None
        view._select_band_active = False
        view._select_band_dragged = False
        view._press_changed_selection = False
        view._rotation_drag_active = False
        view._rotate_cursor = Qt.CursorShape.CrossCursor
        view._rotate_handle_item = None
        view._panning = False
        view._right_pan_active = False
        view._point_annotation_release_pending = False
        view._last_pan_point = None
        view._drag_plan_item_uid = None
        view._drag_handle_index = -2
        view._drag_orig_position = []
        view._drag_handle_corner_count = 0
        view._drag_item_orig_positions = {}
        view._drag_item_orig_paths = {}
        view._drag_item_orig_text_states = {}
        view._drag_uid_orig_items = {}
        view._drag_multi_orig_positions = {}
        view._drag_last_valid_new_pos = []
        view._keyboard_move_dirty = False
        view._selected_uids = set({"t1"} if selected_uids is None else selected_uids)
        view.plan_item_selection_changed = _interaction_support__FakeSignal()
        view.takeoff_selection_changed = _interaction_support__FakeSignal()
        view._handle_infos = []
        view._selection_items = []
        view._current_takeoffs = {
            "t1": Takeoff(
                uid="t1",
                position=[0.0, 0.0, 10.0, 0.0],
                condition_uid="c",
            ),
            "t2": Takeoff(
                uid="t2",
                position=[20.0, 0.0, 30.0, 0.0],
                condition_uid="c",
            ),
        }
        view._current_annotations = {}
        view._hotlink_items = []
        view._current_conditions = {}
        view._scene = None
        view._uid_to_items = {
            "t1": [_interaction_support_FakeItem(1.0, 2.0)],
            "t2": [_interaction_support_FakeItem(3.0, 4.0)],
        }
        view._takeoff_items = []
        view.mapToScene = lambda _point: QtCore.QPointF(10.0, 10.0)
        view.mapFromScene = lambda point: QtCore.QPoint(int(point.x()), int(point.y()))
        view.find_takeoff_at = lambda _scene_pos: "t1"
        view.find_takeoffs_at = lambda _scene_pos: ["t1"]
        view._flush_dirty_positions = lambda: None
        view.update_selection_visuals = lambda *args, **_call_options: None
        view._rubber_band_origin = None
        view._rubber_band = None
        view._update_cursor = lambda *args, **_call_options: None
        view._snap_increments = 1.0
        view._position_before_edit = {}
        view._dirty_positions = {}
        view._dirty_ann_positions = {}
        view.ost_to_scene_delta = lambda dx, dy: (dx, dy)
        return view

    def _make_area_control_point_view(self, selected_uids=None, include_hole=False):
        view = self._make_view(set() if selected_uids is None else selected_uids)
        view._scene = QGraphicsScene()
        self.addCleanup(delete, view._scene)
        view._scene_builder = _interaction_support_FakeSceneBuilder()
        view._annotation_only_selection = False
        view._hidden_layer_uids = set()
        view._current_page = None
        view._current_conditions = self._area_control_point_conditions()
        view._current_takeoffs = self._area_control_point_takeoffs(include_hole)
        view._uid_to_items = self._add_area_control_point_items(
            view._scene, include_hole
        )
        self._install_area_control_point_mapping(view)
        self._install_area_control_point_edit_state(view)
        self._install_area_control_point_flush(view)
        self._install_area_control_point_context_menu(view)
        return view

    @staticmethod
    def _area_control_point_conditions():
        return {
            "area": Condition(
                uid="area",
                condition_type=Condition.TYPE_AREA,
                layer_visible=True,
            ),
            "linear": Condition(
                uid="linear",
                condition_type=Condition.TYPE_LINEAR,
                layer_visible=True,
            ),
        }

    @staticmethod
    def _area_control_point_takeoffs(include_hole):
        takeoffs = {
            "area1": Takeoff(
                uid="area1",
                condition_uid="area",
                page_uid="page-1",
                position=list(_interaction_support_AREA_CP_ORIGINAL_POSITION),
            ),
            "linear1": Takeoff(
                uid="linear1",
                condition_uid="linear",
                page_uid="page-1",
                position=[200.0, 0.0, 300.0, 0.0],
            ),
        }
        if include_hole:
            takeoffs["hole1"] = Takeoff(
                uid="hole1",
                condition_uid="area",
                page_uid="page-1",
                parent_uid="area1",
                position=list(_interaction_support_AREA_CP_HOLE_ORIGINAL_POSITION),
            )
        return takeoffs

    @staticmethod
    def _area_control_point_path_item(uid, points, z_value, *, closed):
        path = QPainterPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if closed:
            path.closeSubpath()
        item = QGraphicsPathItem(path)
        item.setData(0, uid)
        item.setZValue(z_value)
        return item

    def _add_area_control_point_items(self, scene, include_hole):
        area_item = self._area_control_point_path_item(
            "area1",
            [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)],
            0.5,
            closed=True,
        )
        items_by_uid = {"area1": [area_item]}
        if include_hole:
            hole_item = self._area_control_point_path_item(
                "hole1",
                [(20.0, 20.0), (40.0, 20.0), (40.0, 40.0), (20.0, 40.0)],
                0.6,
                closed=True,
            )
            scene.addItem(hole_item)
            items_by_uid["hole1"] = [hole_item]
        linear_item = self._area_control_point_path_item(
            "linear1",
            [(200.0, 0.0), (300.0, 0.0)],
            0.5,
            closed=False,
        )
        scene.addItem(area_item)
        scene.addItem(linear_item)
        items_by_uid["linear1"] = [linear_item]
        return items_by_uid

    @staticmethod
    def _install_area_control_point_mapping(view):
        view._current_annotations = {}
        view._hotlink_items = []
        view._current_page_transform = lambda: None
        view._pt_to_scene = lambda x, y: QtCore.QPointF(float(x), float(y))

        def call_QPointF(point):
            return QtCore.QPointF(point)

        view._scene_pos_to_ost = call_QPointF

        def call_QTransform():
            return QTransform()

        view.transform = call_QTransform

        def QPointF_2(point):
            return QtCore.QPointF(point)

        view.mapToScene = QPointF_2
        view.mapFromScene = lambda point: QtCore.QPoint(int(point.x()), int(point.y()))
        del view.find_takeoff_at
        del view.find_takeoffs_at

    @staticmethod
    def _install_area_control_point_edit_state(view):
        view._position_before_edit = {}
        view._dirty_positions = {}
        view._dirty_ann_positions = {}
        view._ann_db_uid_map = {}
        view._refreshing_overlays = False
        view.positions_flushed = _interaction_support_FakeSignal()
        view.rebuild_count = 0
        view.selection_update_count = 0
        view.snap_invalidations = 0

        def rebuild_current_overlays_from_model():
            view.rebuild_count += 1

        def update_selection_visuals(*_args, **_options):
            view.selection_update_count += 1

        def invalidate_snap_index():
            view.snap_invalidations += 1

        view._rebuild_current_overlays_from_model = rebuild_current_overlays_from_model
        view.update_selection_visuals = update_selection_visuals
        view._invalidate_snap_index = invalidate_snap_index

    @staticmethod
    def _install_area_control_point_flush(view):
        def flush_dirty_positions():
            if view._refreshing_overlays:
                return
            if not view._dirty_positions and not view._dirty_ann_positions:
                return
            if view._dirty_positions:
                view._invalidate_snap_index()
            dirty = dict(view._dirty_positions)
            ann_dirty = dict(view._dirty_ann_positions)
            prev = dict(view._position_before_edit)
            view._dirty_positions.clear()
            view._dirty_ann_positions.clear()
            view._position_before_edit.clear()
            takeoff_changes = [
                (uid, prev.get(uid, []), pos) for uid, pos in dirty.items()
            ]
            ann_changes = [
                (view._ann_db_uid_map.get(uid, uid), ann_type, prev.get(uid, []), pos)
                for uid, (ann_type, pos) in ann_dirty.items()
            ]
            view.positions_flushed.emit(takeoff_changes, ann_changes)

        view._flush_dirty_positions = flush_dirty_positions

    @staticmethod
    def _install_area_control_point_context_menu(view):
        view._add_common_context_submenus = lambda _menu: (0, None, None)
        view._add_context_clipboard_actions = lambda _menu: None
        view._add_context_page_actions = lambda _menu, **_options: None
        view._context_menu_command_trigger = None
        view._context_menu_action_state = lambda _key: {"enabled": True}
        view._suppress_next_context_menu = False
        view.reset_ctrl_held = lambda: None

    def test_area_control_point_target_returns_edge_near_boundary(self):
        view = self._make_area_control_point_view()
        target = view.polygon_control_point_target_at(QtCore.QPointF(50.0, 0.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (50.0, 0.0))

    def test_area_control_point_target_ignores_fill_click(self):
        view = self._make_area_control_point_view()
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 50.0))
        )

    def test_area_control_point_target_prefers_vertex_over_edge(self):
        view = self._make_area_control_point_view()
        target = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 0.0))
        self.assertEqual(target.kind, "vertex")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.vertex_index, 0)

    def test_area_control_point_target_ignores_non_area_takeoffs(self):
        view = self._make_area_control_point_view()
        # A curved linear takeoff stores six values, so only the Condition type
        # (not the vertex count) can keep it from being offered as a polygon.
        view._current_takeoffs["linear1"].position = [
            200.0,
            0.0,
            300.0,
            0.0,
            250.0,
            50.0,
        ]
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(250.0, 0.0))
        )
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(200.0, 0.0))
        )

    def test_area_control_point_target_wraps_to_closing_edge(self):
        view = self._make_area_control_point_view()
        target = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 50.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.edge_index, 3)
        self.assertEqual(target.insert_point, (0.0, 50.0))

    def test_area_control_point_target_vertex_and_edge_hit_boundaries(self):
        view = self._make_area_control_point_view()
        vertex = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 7.0))
        self.assertEqual(vertex.kind, "vertex")
        self.assertEqual(vertex.vertex_index, 0)
        edge = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 9.0))
        self.assertEqual(edge.kind, "edge")
        self.assertEqual(edge.edge_index, 3)
        self.assertEqual(edge.insert_point, (0.0, 9.0))
        self.assertIsNotNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 7.0))
        )
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 9.0))
        )

    def test_area_control_point_hit_tolerance_shrinks_with_zoom(self):
        view = self._make_area_control_point_view()
        view.transform = lambda: QTransform.fromScale(2.0, 2.0)
        near = view.polygon_control_point_target_at(QtCore.QPointF(50.0, 3.0))
        self.assertEqual(near.kind, "edge")
        self.assertEqual(near.edge_index, 0)
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 5.0))
        )

    def test_area_control_point_target_requires_selectable_area(self):
        click = QtCore.QPointF(50.0, 0.0)
        view = self._make_area_control_point_view()
        self.assertIsNotNone(view.polygon_control_point_target_at(click))
        view._selection_enabled = False
        self.assertIsNone(view.polygon_control_point_target_at(click))
        view = self._make_area_control_point_view()
        view._pending_mutation_uids = {"area1"}
        self.assertIsNone(view.polygon_control_point_target_at(click))
        view = self._make_area_control_point_view()
        view._current_conditions["area"].layer_visible = False
        self.assertIsNone(view.polygon_control_point_target_at(click))

    def test_polygon_annotation_control_point_target_excludes_rect_annotations(self):
        view = self._make_area_control_point_view()
        view._current_annotations = {
            "poly1": BidAnnotation(
                uid="poly1",
                annotation_type=ANNOTATION_TYPE_POLYGON,
                position=[300.0, 0.0, 400.0, 0.0, 400.0, 100.0],
            ),
            "rect1": BidAnnotation(
                uid="rect1",
                annotation_type="rect",
                position=[500.0, 0.0, 600.0, 0.0, 600.0, 100.0, 500.0, 100.0],
            ),
        }
        target = view.polygon_control_point_target_at(QtCore.QPointF(350.0, 0.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "poly1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (350.0, 0.0))
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(550.0, 0.0))
        )

    def test_area_control_point_target_supports_parent_with_child_holes(self):
        view = self._make_area_control_point_view(include_hole=True)
        target = view.polygon_control_point_target_at(QtCore.QPointF(50.0, 0.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (50.0, 0.0))

    def test_hole_control_point_target_returns_edge_near_boundary(self):
        view = self._make_area_control_point_view(include_hole=True)
        target = view.polygon_control_point_target_at(QtCore.QPointF(30.0, 20.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "hole1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (30.0, 20.0))

    def test_hole_control_point_target_prefers_vertex_over_edge(self):
        view = self._make_area_control_point_view(include_hole=True)
        target = view.polygon_control_point_target_at(QtCore.QPointF(20.0, 20.0))
        self.assertEqual(target.kind, "vertex")
        self.assertEqual(target.plan_item_uid, "hole1")
        self.assertEqual(target.vertex_index, 0)

    def test_hole_control_point_target_ignores_fill_click(self):
        view = self._make_area_control_point_view(include_hole=True)
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(30.0, 30.0))
        )

    def test_hole_control_point_target_rejects_missing_parent(self):
        view = self._make_area_control_point_view(include_hole=True)
        click = QtCore.QPointF(30.0, 20.0)
        self.assertEqual(
            view.polygon_control_point_target_at(click).plan_item_uid, "hole1"
        )
        view._current_takeoffs["hole1"].parent_uid = "missing-parent"
        self.assertIsNone(view.polygon_control_point_target_at(click))

    def test_hole_control_point_target_rejects_non_area_parent(self):
        view = self._make_area_control_point_view(include_hole=True)
        click = QtCore.QPointF(30.0, 20.0)
        view._current_takeoffs["hole1"].parent_uid = "linear1"
        self.assertIsNone(view.polygon_control_point_target_at(click))

    def test_hole_control_point_target_rejects_nested_hole_parent(self):
        view = self._make_area_control_point_view(include_hole=True)
        view._current_takeoffs["nested"] = Takeoff(
            uid="nested",
            condition_uid="area",
            page_uid="page-1",
            parent_uid="hole1",
            position=[28.0, 30.0, 32.0, 30.0, 30.0, 33.0],
        )
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(30.0, 30.0))
        )

    def _make_hotlink_view(self, *, selected: bool):
        view = self._make_view({"h1"} if selected else set())
        view.hotlink_clicked = _interaction_support_FakeSignal()
        view._current_takeoffs = {}
        view._current_annotations = {
            "h1": BidAnnotation(
                uid="h1",
                annotation_type="hotlink",
                position=[10.0, 10.0],
                properties={"BidPageViewUID": "view-1"},
            )
        }
        path = QPainterPath()
        path.addEllipse(QtCore.QPointF(10.0, 10.0), 5.0, 5.0)
        item = QGraphicsPathItem(path)
        item.setData(0, "h1")
        view._uid_to_items = {"h1": [item]}
        view._hotlink_items = [
            (
                item,
                HotlinkDto(
                    uid="h1",
                    bid_page_uid="page-1",
                    target_view_uid="view-1",
                    center_x=10.0,
                    center_y=10.0,
                    radius=5.0,
                ),
            )
        ]
        view.find_takeoff_at = lambda _scene_pos, cycle_from_uid=None: None
        view.find_takeoffs_at = lambda _scene_pos: []
        view.mapToScene = lambda _point: QtCore.QPointF(10.0, 10.0)
        return view

    def test_pending_hotlink_collision_uses_scene_key_for_hit_testing(self):
        view = self._make_hotlink_view(selected=False)
        item, hotlink = view._hotlink_items[0]
        hotlink.uid = "shared"
        item.setData(0, "shared_hotlink")
        view._uid_to_items = {"shared_hotlink": [item]}
        view._current_conditions = {
            "c": Condition(
                uid="c",
                condition_type=Condition.TYPE_COUNT,
                layer_visible=True,
            )
        }
        view._current_takeoffs = {
            "shared": Takeoff(uid="shared", condition_uid="c", position=[10.0, 10.0])
        }
        view._current_annotations = {
            "shared_hotlink": BidAnnotation(
                uid="shared",
                annotation_type="hotlink",
                position=[10.0, 10.0],
                properties={"BidPageViewUID": "view-1"},
            )
        }
        click = QtCore.QPointF(10.0, 10.0)
        self.assertIs(view.find_hotlink_at(click), hotlink)
        view._pending_mutation_uids = {"shared"}
        self.assertIs(view.find_hotlink_at(click), hotlink)
        view._pending_mutation_uids = {"shared_hotlink"}
        self.assertIsNone(view.find_hotlink_at(click))

    def test_hotlink_placement_release_skips_hotlink_hit_testing(self):
        view = self._make_hotlink_view(selected=False)
        view._cursor_mode = "annotation_place"
        view._annotation_place_type = "hotlink"
        view.annotation_place_release_consumed = True
        calls = []
        view.find_hotlink_at = lambda _scene_pos: calls.append("hit-test") or None
        release = _interaction_support_FakeMouseEvent(buttons=Qt.MouseButton.NoButton)
        view.mouseReleaseEvent(release)
        self.assertTrue(release.accepted)
        self.assertEqual(calls, [])
        self.assertEqual(view.hotlink_clicked.emitted, [])

    def test_hotlink_placement_press_does_not_fall_through_to_hit_testing(self):
        view = self._make_hotlink_view(selected=False)
        view._cursor_mode = "annotation_place"
        view._annotation_place_type = "hotlink"
        press_calls = []
        hit_test_calls = []

        def _place_press(event):
            press_calls.append(event.pos())
            event.accept()
            return True

        view.handle_annotation_place_press = _place_press
        view.find_hotlink_at = lambda _scene_pos: hit_test_calls.append("hit") or None
        press = _interaction_support_FakeMouseEvent()
        view.mousePressEvent(press)
        self.assertTrue(press.accepted)
        self.assertEqual(len(press_calls), 1)
        self.assertEqual(hit_test_calls, [])
        self.assertEqual(view.hotlink_clicked.emitted, [])

    def test_repeated_hotlink_placements_do_not_navigate_but_later_clicks_do(self):
        view = self._make_hotlink_view(selected=False)
        hit_test_calls = []

        def _place_press(event):
            event.accept()
            view.annotation_place_release_consumed = True
            return True

        view.handle_annotation_place_press = _place_press
        view.find_hotlink_at = lambda _scene_pos: hit_test_calls.append("hit") or "h1"
        for expected_clicks in (1, 2):
            view._cursor_mode = "annotation_place"
            view._annotation_place_type = "hotlink"
            calls_before_placement = len(hit_test_calls)
            view.mousePressEvent(_interaction_support_FakeMouseEvent())
            placement_release = _interaction_support_FakeMouseEvent(
                buttons=Qt.MouseButton.NoButton
            )
            view.mouseReleaseEvent(placement_release)
            self.assertTrue(placement_release.accepted)
            self.assertEqual(len(view.hotlink_clicked.emitted), expected_clicks - 1)
            self.assertEqual(len(hit_test_calls), calls_before_placement)
            view._cursor_mode = "select"
            calls_before_click = len(hit_test_calls)
            view.mousePressEvent(_interaction_support_FakeMouseEvent())
            view.mouseReleaseEvent(
                _interaction_support_FakeMouseEvent(buttons=Qt.MouseButton.NoButton)
            )
            self.assertEqual(view.hotlink_clicked.emitted, [("h1",)] * expected_clicks)
            self.assertGreater(len(hit_test_calls), calls_before_click)

    def test_programmatic_sql_selection_refreshes_cursor_without_mouse_move(self):
        # Authoritative SQL hydration may rebuild the selected item while keeping
        # the same UID, so the idempotent selection projection must also refresh.
        view = self._make_view({"t1"})
        view._annotation_only_selection = False
        view._current_conditions = {
            "c": Condition(
                uid="c",
                condition_type=Condition.TYPE_LINEAR,
                layer_visible=True,
            )
        }
        viewport = _interaction_support_FakeCursorViewport()
        view.viewport = lambda: viewport
        view._last_mouse_vp_pos = QtCore.QPoint(10, 10)
        view.find_selected_movable_at = lambda _scene_pos: (
            "t1" if "t1" in view._selected_uids else None
        )
        view._update_cursor = lambda vp_pos=None: InputHandlerMixin._update_cursor(
            view, vp_pos
        )
        self.assertIsNone(viewport.cursor)
        SelectionManagerMixin.set_selected_uids(view, {"t1"})
        self.assertEqual(view._selected_uids, {"t1"})
        self.assertEqual(viewport.cursor, Qt.CursorShape.SizeAllCursor)
        SelectionManagerMixin.clear_selection(view)
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(viewport.cursor, Qt.CursorShape.ArrowCursor)

    def test_a_selection_another_session_holds_shows_the_not_allowed_cursor(self):
        view = self._make_view({"t1"})
        viewport = _interaction_support_FakeCursorViewport()
        view.viewport = lambda: viewport
        view._last_mouse_vp_pos = QtCore.QPoint(10, 10)
        over_item = {"value": True}
        view.find_selected_movable_at = lambda _scene_pos: (
            "t1" if over_item["value"] else None
        )
        view._update_cursor = lambda vp_pos=None: InputHandlerMixin._update_cursor(
            view, vp_pos
        )
        SelectionManagerMixin.set_geometry_edit_refused(view, True)
        self.assertEqual(viewport.cursor, Qt.CursorShape.ForbiddenCursor)
        over_item["value"] = False
        view._update_cursor()
        self.assertEqual(viewport.cursor, Qt.CursorShape.ArrowCursor)
        over_item["value"] = True
        SelectionManagerMixin.set_geometry_edit_refused(view, False)
        self.assertEqual(viewport.cursor, Qt.CursorShape.SizeAllCursor)

    def _make_named_view_resize_view(self):
        view = _interaction_support_InputHandlerHarness()
        view._snap_increments = 0
        ann = BidAnnotation(
            uid="nv1",
            annotation_type="namedview",
            position=[100.0, 80.0, 10.0, 20.0, 100.0, 20.0, 10.0, 80.0, 0.0],
            color="#008000",
        )
        return view, ann

    def test_named_view_handles_use_normalized_edit_corner_order(self):
        _view, ann = self._make_named_view_resize_view()
        self.assertEqual(
            SelectionManagerMixin._get_ann_corners_ost(ann),
            [10.0, 20.0, 100.0, 20.0, 100.0, 80.0, 10.0, 80.0],
        )


class PlanViewInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def test_text_annotation_toolbar_hides_when_selection_clears(self):
        view = self._make_plan_view()
        _annotation, _item = self._add_text_annotation(view, text="Before")
        view._selected_uids = {"a1"}
        self.assertTrue(view._select_text_annotation_label("a1"))
        self.assertFalse(view._condition_text_toolbar.isHidden())
        view.clear_selection()
        self.assertIsNone(view._selected_text_item)
        self.assertIsNone(view._selected_text_annotation_uid)
        self.assertTrue(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def test_deleted_text_target_clears_toolbar_and_keeps_remaining_selection(self):
        view = self._make_plan_view()
        annotation_1, item_1 = self._add_text_annotation(view, uid="a1", text="First")
        annotation_2, item_2 = self._add_text_annotation(view, uid="a2", text="Second")
        view._current_annotations = {"a1": annotation_1, "a2": annotation_2}
        view._uid_to_items = {"a1": [item_1], "a2": [item_2]}
        view._selected_uids = {"a1", "a2"}
        self.assertTrue(view._select_text_annotation_label("a1"))
        view._current_annotations.pop("a1")
        view._uid_to_items.pop("a1")
        view._scene.removeItem(item_1)
        view.update_selection_visuals()
        self.assertEqual(view.get_selected_uids(), ["a2"])
        self.assertIsNone(view._selected_text_item)
        self.assertIsNone(view._selected_text_annotation_uid)
        self.assertTrue(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def test_deleting_unselected_annotation_keeps_valid_text_toolbar_target(self):
        view = self._make_plan_view()
        annotation_1, item_1 = self._add_text_annotation(view, uid="a1", text="First")
        annotation_2, item_2 = self._add_text_annotation(view, uid="a2", text="Second")
        view._current_annotations = {"a1": annotation_1, "a2": annotation_2}
        view._uid_to_items = {"a1": [item_1], "a2": [item_2]}
        view._selected_uids = {"a2"}
        self.assertTrue(view._select_text_annotation_label("a2"))
        view._current_annotations.pop("a1")
        view._uid_to_items.pop("a1")
        view._scene.removeItem(item_1)
        view.update_selection_visuals()
        self.assertEqual(view.get_selected_uids(), ["a2"])
        self.assertIs(view._selected_text_item, item_2)
        self.assertEqual(view._selected_text_annotation_uid, "a2")
        self.assertFalse(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def test_text_annotation_selection_outline_uses_resize_box_bounds(self):
        view = self._make_plan_view()
        annotation = BidAnnotation(
            uid="a1",
            annotation_type="text",
            position=[500.0, 500.0, 300.0, 200.0],
            properties={"Text": "Before", "FontColor": 0, "FontSize": 12},
        )
        item = QGraphicsTextItem("Before")
        item.setData(0, "a1")
        item.setPos(20, 30)
        item.setTextWidth(80)
        view._scene.addItem(item)
        view._uid_to_items = {"a1": [item]}
        view._current_annotations = {"a1": annotation}
        view._selected_uids = {"a1"}
        view.update_selection_visuals(emit=False)
        outline = self._first_selection_outline(view)
        outline_rect = outline.polygon().boundingRect()
        self.assertEqual(outline.pen().style(), QtCore.Qt.PenStyle.DashLine)
        self.assertEqual(outline.pen().color(), QColor(128, 128, 128))
        self.assertEqual(outline_rect, QtCore.QRectF(350.0, 400.0, 300.0, 200.0))
        self.assertNotEqual(
            outline_rect, item.mapToScene(item.boundingRect()).boundingRect()
        )
        self.assertEqual(outline.data(0), "a1")
        self.assertEqual(len(view._selection_items), 9)
        self.assertEqual(len(view._handle_infos), 8)
        view.cleanup()

    def test_inline_text_annotation_edit_outline_uses_resize_box_bounds(self):
        view = self._make_plan_view()
        annotation = BidAnnotation(
            uid="a1",
            annotation_type="text",
            position=[100.0, 100.0, 80.0, 40.0],
            properties={"Text": "Before", "FontColor": 0, "FontSize": 12},
        )
        item = QGraphicsTextItem("Before")
        item.setData(0, "a1")
        item.setTextWidth(20)
        view._scene.addItem(item)
        view._uid_to_items = {"a1": [item]}
        view._current_annotations = {"a1": annotation}
        view._selection_enabled = True
        self.assertTrue(view._begin_text_annotation_edit("a1"))
        view._selected_uids = {"a1"}
        view.update_selection_visuals(emit=False)
        outline = self._first_selection_outline(view)
        self.assertEqual(outline.pen().style(), QtCore.Qt.PenStyle.DashLine)
        self.assertEqual(outline.pen().color(), QColor(128, 128, 128))
        self.assertEqual(
            outline.polygon().boundingRect(),
            QtCore.QRectF(60.0, 80.0, 80.0, 40.0),
        )
        self.assertNotEqual(
            outline.polygon().boundingRect(),
            item.mapToScene(item.boundingRect()).boundingRect(),
        )
        view.cleanup()

    def test_clipped_text_annotation_hitbox_excludes_hidden_overflow(self):
        view = self._make_plan_view()
        annotation = BidAnnotation(
            uid="a1",
            annotation_type="text",
            position=[100.0, 100.0, 80.0, 20.0],
            properties={"Text": "Before", "FontColor": 0, "FontSize": 12},
        )
        item = ClippedTextGraphicsItem(
            "Line 1\nLine 2\nLine 3",
            QtCore.QRectF(0.0, 0.0, 80.0, 20.0),
        )
        item.setData(0, "a1")
        item.setTextWidth(80.0)
        view._scene.addItem(item)
        view._uid_to_items = {"a1": [item]}
        view._current_annotations = {"a1": annotation}
        view._selection_enabled = True
        self.assertIn("a1", view.find_takeoffs_at(QtCore.QPointF(5.0, 5.0)))
        self.assertNotIn("a1", view.find_takeoffs_at(QtCore.QPointF(5.0, 40.0)))
        view.cleanup()

    def test_select_objects_in_current_area_uses_visible_takeoff_rules(self):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        view._current_conditions = {
            "visible-condition": Condition(
                uid="visible-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=True,
            ),
            "hidden-condition": Condition(
                uid="hidden-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=False,
            ),
        }
        view._current_takeoffs = {
            "visible-area": Takeoff(
                uid="visible-area",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            ),
            "hidden-area": Takeoff(
                uid="hidden-area",
                condition_uid="hidden-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[30.0, 0.0, 50.0, 0.0, 50.0, 20.0],
            ),
            "other-area": Takeoff(
                uid="other-area",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-2",
                position=[0.0, 30.0, 20.0, 30.0, 20.0, 50.0],
            ),
            "other-page": Takeoff(
                uid="other-page",
                condition_uid="visible-condition",
                page_uid="page-2",
                area_uid="area-1",
                position=[30.0, 30.0, 50.0, 30.0, 50.0, 50.0],
            ),
        }
        view._current_annotations = {}
        view._uid_to_items = {}
        view._selection_enabled = True
        view._cursor_mode = "select"
        for uid in view._current_takeoffs:
            item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
            item.setData(0, uid)
            view._scene.addItem(item)
            view._uid_to_items[uid] = [item]
        applied = []
        view.takeoff_selection_command_applied.connect(
            lambda uids: applied.append(list(uids))
        )
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, {"visible-area"})
        self.assertEqual(applied, [["visible-area"]])
        self.assertEqual(len(view._handle_infos), 6)
        view.cleanup()

    def test_select_objects_without_area_selects_all_visible_current_page_takeoffs(
        self,
    ):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        view._current_conditions = {
            "visible-condition": Condition(
                uid="visible-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=True,
            ),
            "hidden-condition": Condition(
                uid="hidden-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=False,
            ),
        }
        view._current_takeoffs = {
            "area-1": Takeoff(
                uid="area-1",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            ),
            "area-2": Takeoff(
                uid="area-2",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-2",
                position=[0.0, 30.0, 20.0, 30.0, 20.0, 50.0],
            ),
            "hidden": Takeoff(
                uid="hidden",
                condition_uid="hidden-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[30.0, 0.0, 50.0, 0.0, 50.0, 20.0],
            ),
            "other-page": Takeoff(
                uid="other-page",
                condition_uid="visible-condition",
                page_uid="page-2",
                area_uid="area-1",
                position=[30.0, 30.0, 50.0, 30.0, 50.0, 50.0],
            ),
        }
        view._current_annotations = {}
        view._uid_to_items = {}
        view._selection_enabled = True
        view._cursor_mode = "select"
        for uid in view._current_takeoffs:
            item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
            item.setData(0, uid)
            view._scene.addItem(item)
            view._uid_to_items[uid] = [item]
        view.select_takeoffs_in_area(None)
        self.assertEqual(view._selected_uids, {"area-1", "area-2"})
        view.cleanup()

    def test_select_objects_in_area_is_ignored_when_selection_is_unavailable(self):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        condition = Condition(
            uid="area-condition",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        view._current_conditions = {condition.uid: condition}
        view._current_takeoffs = {
            "area-takeoff": Takeoff(
                uid="area-takeoff",
                condition_uid=condition.uid,
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
        }
        view._current_annotations = {}
        item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
        item.setData(0, "area-takeoff")
        view._scene.addItem(item)
        view._uid_to_items = {"area-takeoff": [item]}
        applied = []
        view.takeoff_selection_command_applied.connect(
            lambda uids: applied.append(list(uids))
        )
        view._selection_enabled = True
        view._cursor_mode = "pan"
        view.select_takeoffs_in_area("area-1")
        view._cursor_mode = "select"
        view._selection_enabled = False
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(applied, [])
        view._selection_enabled = True
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, {"area-takeoff"})
        self.assertEqual(applied, [["area-takeoff"]])
        view.cleanup()

    def test_select_objects_in_current_area_allows_reenabled_layer(self):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        condition = Condition(
            uid="area-condition",
            condition_type=Condition.TYPE_AREA,
            layer_visible=False,
        )
        view._current_conditions = {condition.uid: condition}
        view._current_takeoffs = {
            "area-takeoff": Takeoff(
                uid="area-takeoff",
                condition_uid=condition.uid,
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
        }
        view._current_annotations = {}
        item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
        item.setData(0, "area-takeoff")
        view._scene.addItem(item)
        view._uid_to_items = {"area-takeoff": [item]}
        view._selection_enabled = True
        view._cursor_mode = "select"
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, set())
        condition.layer_visible = True
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, {"area-takeoff"})
        view.cleanup()

    def _make_takeoff_command_view(self):
        view = self._make_plan_view()
        self.addCleanup(view.cleanup)
        view._current_conditions = {
            uid: Condition(
                uid=uid, condition_type=Condition.TYPE_AREA, layer_visible=visible
            )
            for uid, visible in (("shown", True), ("hidden", False))
        }
        view._current_takeoffs = {
            uid: Takeoff(
                uid=uid,
                condition_uid=condition_uid,
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
            for uid, condition_uid in (
                ("area-1", "shown"),
                ("area-2", "shown"),
                ("hidden-area", "hidden"),
            )
        }
        view._current_annotations = {
            "note": BidAnnotation(
                uid="note",
                annotation_type="rect",
                page_uid="page-1",
                position=[0.0, 0.0, 20.0, 20.0],
            )
        }
        view.set_selection_enabled(True)
        view._cursor_mode = CURSOR_MODE_SELECT
        view.set_selected_uids({"note"})
        self.assertEqual(view.get_selected_uids(), ["note"])
        applied = []
        view.takeoff_selection_command_applied.connect(
            lambda uids: applied.append(list(uids))
        )
        return view, applied

    def test_select_takeoffs_is_ignored_when_selection_is_unavailable(self):
        view, applied = self._make_takeoff_command_view()
        for enabled, mode in ((True, CURSOR_MODE_PAN), (False, CURSOR_MODE_SELECT)):
            with self.subTest(enabled=enabled, mode=mode):
                view._selection_enabled = enabled
                view._cursor_mode = mode
                view.select_takeoff_uids(["area-1"])
                self.assertEqual(view.get_selected_uids(), ["note"])
                self.assertEqual(applied, [])

    def test_select_takeoffs_replaces_the_selection_with_visible_takeoffs_only(self):
        view, applied = self._make_takeoff_command_view()
        view.select_takeoff_uids(["area-2", "area-1", "hidden-area", "note", "gone"])
        self.assertEqual(view.get_selected_uids(), ["area-1", "area-2"])
        self.assertEqual(applied, [["area-1", "area-2"]])

    def test_select_takeoffs_without_a_visible_takeoff_keeps_the_selection(self):
        view, applied = self._make_takeoff_command_view()
        for uids in ([], ["gone"], ["note"], ["hidden-area"]):
            with self.subTest(uids=uids):
                view.select_takeoff_uids(uids)
                self.assertEqual(view.get_selected_uids(), ["note"])
                self.assertEqual(applied, [])

    def test_set_selected_uids_skips_hidden_objects_and_can_stay_silent(self):
        view, _applied = self._make_takeoff_command_view()
        changes = []
        view.takeoff_selection_changed.connect(
            lambda uids: changes.append(("takeoffs", list(uids)))
        )
        view.plan_item_selection_changed.connect(
            lambda uids: changes.append(("items", list(uids)))
        )
        view.set_selected_uids({"note", "hidden-area"})
        self.assertEqual(view.get_selected_uids(), ["note"])
        self.assertEqual(changes, [])
        view.set_selected_uids({"area-1", "hidden-area"}, emit=False)
        self.assertEqual(view.get_selected_uids(), ["area-1"])
        self.assertEqual(changes, [])
        view.set_selected_uids({"area-2"})
        self.assertCountEqual(
            changes, [("takeoffs", ["area-2"]), ("items", ["area-2"])]
        )

    def test_hidden_layer_prunes_existing_takeoff_selection(self):
        view = self._make_plan_view()
        condition = Condition(
            uid="area-condition",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        view._current_conditions = {condition.uid: condition}
        view._current_takeoffs = {
            "area": Takeoff(
                uid="area",
                condition_uid=condition.uid,
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
        }
        view._current_annotations = {}
        item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
        item.setData(0, "area")
        view._scene.addItem(item)
        view._uid_to_items = {"area": [item]}
        emitted = []
        plan_emitted = []
        view.takeoff_selection_changed.connect(lambda uids: emitted.append(list(uids)))
        view.plan_item_selection_changed.connect(
            lambda uids: plan_emitted.append(list(uids))
        )
        view.set_selected_uids({"area"})
        self.assertEqual(view._selected_uids, {"area"})
        self.assertEqual(emitted[-1], ["area"])
        condition.layer_visible = False
        view.update_selection_visuals()
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(view._selection_items, [])
        self.assertEqual(emitted[-1], [])
        self.assertEqual(plan_emitted[-1], [])
        view.cleanup()

    def _add_text_annotation(
        self,
        view,
        *,
        uid="a1",
        text="Text",
        page_uid="",
        position=None,
        font_size=12,
    ):
        if position is None:
            position = [0.0, 0.0, 80.0, 24.0]
        annotation = BidAnnotation(
            uid=uid,
            annotation_type="text",
            page_uid=page_uid,
            position=list(position),
            properties={
                "Text": text,
                "FontName": "Arial",
                "FontColor": 0,
                "FontSize": font_size,
                "FontBold": False,
                "FontItalic": False,
                "FontUnderline": False,
                "TextAlign": 0,
            },
        )
        item = QGraphicsTextItem(text)
        item.setData(0, uid)
        item.setFont(QFont("Arial", font_size))
        item.setTextWidth(position[2])
        view._scene.addItem(item)
        view._uid_to_items = {uid: [item]}
        view._current_annotations = {uid: annotation}
        view._selection_enabled = True
        return annotation, item

    def _held_item_view(self, provider):
        view = self._make_plan_view()
        view.resize(300, 300)
        item = QGraphicsRectItem(0.0, 0.0, 40.0, 40.0)
        item.setData(0, "t1")
        view._scene.addItem(item)
        view._current_conditions = {
            "c": Condition(
                uid="c", condition_type=Condition.TYPE_LINEAR, layer_visible=True
            )
        }
        view._current_takeoffs = {"t1": Takeoff(uid="t1", condition_uid="c")}
        view.set_plan_item_lock_message_provider(provider)
        over = view.mapFromScene(QPointF(20.0, 20.0))
        away = view.mapFromScene(QPointF(-400.0, -400.0))
        self.addCleanup(view.cleanup)
        return view, over, away

    def _hover(self, view, viewport_pos):
        shown = []
        tooltip = SimpleNamespace(
            showText=lambda *args: shown.append(("show", args[1])),
            hideText=lambda: shown.append(("hide",)),
        )
        event = QHelpEvent(
            QtCore.QEvent.Type.ToolTip,
            viewport_pos,
            view.viewport().mapToGlobal(viewport_pos),
        )
        with patch.object(selection_manager_module, "QToolTip", tooltip):
            handled = view.viewportEvent(event)
        return handled, shown

    def test_hovering_an_item_another_session_holds_names_the_holder(self):
        asked = []
        message = "This item is being edited by Alice on PC-7."

        def provider(uid):
            asked.append(uid)
            return message

        view, over, _away = self._held_item_view(provider)
        handled, shown = self._hover(view, over)
        self.assertTrue(handled)
        self.assertEqual(shown, [("show", message)])
        self.assertEqual(asked, ["t1"])

    def test_hovering_a_free_item_or_empty_space_shows_no_holder(self):
        asked = []

        def provider(uid):
            asked.append(uid)
            return ""

        view, over, away = self._held_item_view(provider)
        for position in (over, away):
            with self.subTest(position=position):
                _handled, shown = self._hover(view, position)
                self.assertNotIn("show", [entry[0] for entry in shown])
        self.assertEqual(asked, ["t1"])

    def test_without_a_provider_or_outside_select_mode_nothing_is_asked(self):
        asked = []

        def provider(uid):
            asked.append(uid)
            return "held"

        view, over, _away = self._held_item_view(provider)
        view._cursor_mode = CURSOR_MODE_PLACE
        _handled, shown = self._hover(view, over)
        self.assertNotIn("show", [entry[0] for entry in shown])
        view._cursor_mode = CURSOR_MODE_SELECT
        view.set_plan_item_lock_message_provider(None)
        _handled, shown = self._hover(view, over)
        self.assertNotIn("show", [entry[0] for entry in shown])
        self.assertEqual(asked, [])

    def test_mouse_moves_never_ask_for_the_holder(self):
        asked = []
        view, over, _away = self._held_item_view(lambda uid: asked.append(uid) or "")
        view._update_cursor(over)
        view._update_cursor(over + QtCore.QPoint(3, 3))
        self.assertEqual(asked, [])

    def _make_plan_view(self, *, load_coordinator=None, annotation_renderer=None):
        view = TakeoffPlanView(
            color_service=FakeColorService(),
            rendering_service=FakeRenderingService(),
            load_coordinator=load_coordinator or FakeLoadCoordinator(),
            takeoff_renderer=FakeTakeoffRenderer(),
            annotation_renderer=annotation_renderer or FakeAnnotationRenderer(),
            linear_geometry=FakeLinearGeometry(),
        )
        # Release test-owned windows before another test enters a native popup
        # loop. cleanup() releases services, but does not destroy the Qt widget.
        owned = [view]

        def clear():
            return owned.clear()

        view.destroyed.connect(clear)

        def release_view():
            if owned:
                delete(owned[0])

        self.addCleanup(release_view)
        # Production window composition projects access immediately after
        # constructing the view. Tests exercising edit workflows must model
        # that contract explicitly.
        view.set_editing_enabled(True)
        return view

    def _first_selection_outline(self, view):
        return next(
            item
            for item in view._selection_items
            if isinstance(item, QGraphicsPolygonItem)
        )


_CORNER = SelectionManagerMixin._CORNER_HALF
_MID = SelectionManagerMixin._MID_HALF


def _app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _CoordinateSystem:
    def parse_position(self, position):
        return list(position)

    def transform_vertices_to_2d(self, position):
        return [float(value) * 2.0 for value in position]


class _SceneBuilder:
    def get_coordinate_system(self):
        return _CoordinateSystem()


class _CurvedGeometry:
    def proc_curved_pos(self, _raw_pos, x1, y1, x2, y2, cx, cy):
        return x1, y1, x2, y2, cx + 1.0, cy + 1.0


class _HandleHarness(SelectionManagerMixin):
    def __init__(self):
        self._scene_builder = _SceneBuilder()
        self._linear_geom = _CurvedGeometry()
        self._current_annotations = {}
        self._current_takeoffs = {}
        self._current_conditions = {}
        self._uid_to_items = {}
        self.corners = {}

    def _pt_to_scene(self, x, y):
        return QPointF(float(x), float(y))

    def _make_selection_handle(self, x, y, half, cursor):
        return ("handle", x, y, half, cursor)

    def _make_endpoint_handles(self, tx_pos):
        return [("endpoints", list(tx_pos))]

    def _make_text_annotation_selection_items(self, ann, uid, _cs):
        return [("text", uid, ann.annotation_type)]

    def _get_ann_corners_ost(self, ann):
        return self.corners.get(ann.annotation_type, [])

    def _make_bbox_handles(self, pts):
        return [("bbox", [(point.x(), point.y()) for point in pts])]


def _annotation(annotation_type, position, *, interactive=True, valid=True):
    return SimpleNamespace(
        annotation_type=annotation_type,
        position=position,
        is_interactive=interactive,
        has_valid_position=valid,
    )


def _add_takeoff(harness, position, *, linear=False, area=False, curve=-1):
    harness._current_takeoffs["t"] = SimpleNamespace(
        condition_uid="c", position=position, curve=curve
    )
    harness._current_conditions["c"] = SimpleNamespace(is_linear=linear, is_area=area)


def _ink_item(points):
    path = QPainterPath()
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)
    return QGraphicsPathItem(path)


class TakeoffSelectionHandleTests(unittest.TestCase):
    def setUp(self):
        _app()

    def test_missing_or_unplaced_takeoff_has_no_handles(self):
        harness = _HandleHarness()
        self.assertEqual(harness._create_single_handles("t"), [])
        harness._current_takeoffs["t"] = SimpleNamespace(
            condition_uid="c", position=[1.0, 2.0], curve=-1
        )
        self.assertEqual(harness._create_single_handles("t"), [])
        _add_takeoff(harness, [])
        self.assertEqual(harness._create_single_handles("t"), [])

    def test_straight_linear_takeoff_uses_endpoint_handles(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], linear=True, curve=-1)
        self.assertEqual(
            harness._create_single_handles("t"),
            [("endpoints", [2.0, 4.0, 6.0, 8.0, 10.0, 12.0])],
        )
        _add_takeoff(harness, [1.0, 2.0, 3.0, 4.0], linear=True, curve=0)
        self.assertEqual(
            harness._create_single_handles("t"),
            [("endpoints", [2.0, 4.0, 6.0, 8.0])],
        )

    def test_curved_linear_takeoff_adds_control_handle(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [0.0, 0.0, 4.0, 0.0, 2.0, 1.0], linear=True, curve=0)
        ep_cursor = cursor_for_direction(8.0, 0.0)
        mid_cursor = resize_cursor_for_edge(8.0, 0.0)
        self.assertEqual(
            harness._create_single_handles("t"),
            [
                ("handle", 0.0, 0.0, _CORNER, ep_cursor),
                ("handle", 8.0, 0.0, _CORNER, ep_cursor),
                ("handle", 6.0, 4.0, _CORNER, mid_cursor),
            ],
        )

    def test_area_takeoff_has_corner_and_midpoint_handles(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [0.0, 0.0, 2.0, 0.0, 2.0, 1.0], area=True)
        handles = harness._create_single_handles("t")
        self.assertEqual(
            [handle[1:4] for handle in handles],
            [
                (0.0, 0.0, _CORNER),
                (4.0, 0.0, _CORNER),
                (4.0, 2.0, _CORNER),
                (2.0, 0.0, _MID),
                (4.0, 1.0, _MID),
                (2.0, 1.0, _MID),
            ],
        )
        self.assertEqual(handles[1][4], resize_cursor_for_edge(4.0, 0.0))
        self.assertEqual(handles[3][4], resize_cursor_for_edge(4.0, 0.0))
        _add_takeoff(harness, [0.0, 0.0, 2.0], area=True)
        self.assertEqual(harness._create_single_handles("t"), [])

    def test_point_takeoff_has_one_move_handle(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [1.0, 2.0])
        self.assertEqual(
            harness._create_single_handles("t"),
            [("handle", 2.0, 4.0, _CORNER, Qt.CursorShape.SizeAllCursor)],
        )
        _add_takeoff(harness, [1.0])
        self.assertEqual(harness._create_single_handles("t"), [])


class AnnotationSelectionHandleTests(unittest.TestCase):
    def setUp(self):
        _app()

    def _handles(self, harness, annotation):
        harness._current_annotations["a"] = annotation
        return harness._create_single_handles("a")

    def test_non_interactive_or_invalid_annotation_has_no_handles(self):
        harness = _HandleHarness()
        self.assertEqual(
            self._handles(
                harness, _annotation("line", [0, 0, 1, 1], interactive=False)
            ),
            [],
        )
        self.assertEqual(
            self._handles(harness, _annotation("line", [0, 0, 1, 1], valid=False)),
            [],
        )

    def test_line_types_use_endpoint_handles(self):
        for annotation_type in ("line", "arrow", "dimension"):
            with self.subTest(annotation_type=annotation_type):
                harness = _HandleHarness()
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 1, 2, 3])),
                    [("endpoints", [0.0, 2.0, 4.0, 6.0])],
                )

    def test_hotlink_has_one_move_handle(self):
        harness = _HandleHarness()
        self.assertEqual(
            self._handles(harness, _annotation("hotlink", [1, 2, 9, 9])),
            [("handle", 2.0, 4.0, _CORNER, Qt.CursorShape.SizeAllCursor)],
        )

    def test_ink_uses_first_usable_path_item_endpoints(self):
        harness = _HandleHarness()
        self.assertEqual(self._handles(harness, _annotation("ink", [0, 0, 1, 1])), [])
        short_item = QGraphicsPathItem(QPainterPath())
        stroke = _ink_item([(1.0, 2.0), (3.0, 4.0), (5.0, 7.0)])
        harness._uid_to_items["a"] = [object(), short_item, stroke]
        self.assertEqual(
            self._handles(harness, _annotation("ink", [0, 0, 1, 1])),
            [
                ("handle", 1.0, 2.0, _CORNER, Qt.CursorShape.ArrowCursor),
                ("handle", 5.0, 7.0, _CORNER, Qt.CursorShape.ArrowCursor),
            ],
        )
        harness._uid_to_items["a"] = [short_item]
        self.assertEqual(self._handles(harness, _annotation("ink", [0, 0, 1, 1])), [])

    def test_text_delegates_to_text_selection_items(self):
        harness = _HandleHarness()
        self.assertEqual(
            self._handles(harness, _annotation("text", [0, 0, 4, 4])),
            [("text", "a", "text")],
        )

    def test_box_types_use_bbox_handles_only_with_corners(self):
        for annotation_type in ("rect", "oval", "highlight", "namedview"):
            with self.subTest(annotation_type=annotation_type):
                harness = _HandleHarness()
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 0, 1, 1])),
                    [],
                )
                harness.corners[annotation_type] = [0, 0, 1, 0]
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 0, 1, 1])),
                    [("bbox", [(0.0, 0.0), (2.0, 0.0)])],
                )

    def test_polygon_types_use_vertex_and_midpoint_handles(self):
        for annotation_type in ("polygon", "cloud"):
            with self.subTest(annotation_type=annotation_type):
                harness = _HandleHarness()
                handles = self._handles(
                    harness, _annotation(annotation_type, [0, 0, 1, 0, 1, 1])
                )
                self.assertEqual(
                    [handle[1:4] for handle in handles],
                    [
                        (0.0, 0.0, _CORNER),
                        (2.0, 0.0, _CORNER),
                        (2.0, 2.0, _CORNER),
                        (1.0, 0.0, _MID),
                        (2.0, 1.0, _MID),
                        (1.0, 1.0, _MID),
                    ],
                )
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 0, 1])),
                    [],
                )

    def test_unknown_annotation_type_has_no_handles(self):
        harness = _HandleHarness()
        self.assertEqual(self._handles(harness, _annotation("other", [0, 0])), [])


class SelectionOnRealItemsTests(unittest.TestCase):
    """Hit tests, handles, borders and cursors with items of a real plan view.

    The coordinate system maps one unit to one scene unit, so every expected value
    can be read off the positions.
    """

    TURNED = QTransform(0.0, 1.0, -1.0, 0.0, 300.0, 0.0)
    MIRRORED = QTransform(-1.0, 0.0, 0.0, 1.0, 500.0, 0.0)
    HALF_TURN = QTransform(-0.5, 0.0, 0.0, -0.5, 0.0, 0.0)
    NOT_INVERTIBLE = QTransform(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    ANGLE = math.atan2(3.0, 4.0)

    _make_plan_view = PlanViewInteractionTests._make_plan_view

    def setUp(self):
        _app()

    def _view(self, page=None, zoom=None):
        view = self._make_plan_view()
        view.resize(500, 400)
        view._selection_enabled = True
        view._cursor_mode = CURSOR_MODE_SELECT
        view._current_conditions = {
            "area": Condition(uid="area", condition_type=Condition.TYPE_AREA),
            "line": Condition(uid="line", condition_type=Condition.TYPE_LINEAR),
            "count": Condition(uid="count", condition_type=Condition.TYPE_COUNT),
            "hidden": Condition(
                uid="hidden", condition_type=Condition.TYPE_AREA, layer_visible=False
            ),
        }
        view._scene.setSceneRect(-2000.0, -2000.0, 4000.0, 4000.0)
        view.setTransform(zoom or QTransform())
        if page is not None:
            view._current_page_transform = lambda: page
        return view

    @staticmethod
    def _add_item(view, uid, item, z=0.0):
        item.setData(0, uid)
        item.setZValue(z)
        view._scene.addItem(item)
        view._uid_to_items.setdefault(uid, []).append(item)
        return item

    def _takeoff(self, view, uid, position=(), item=None, condition="area", **values):
        view._current_takeoffs[uid] = Takeoff(
            uid=uid,
            condition_uid=condition,
            position=[float(value) for value in position],
            **values,
        )
        return None if item is None else self._add_item(view, uid, item)

    def _mark(self, view, uid, kind, position, item=None, **values):
        view._current_annotations[uid] = BidAnnotation(
            uid=uid,
            annotation_type=kind,
            position=[float(value) for value in position],
            **values,
        )
        return None if item is None else self._add_item(view, uid, item)

    @staticmethod
    def _path(x, y, width, height):
        path = QPainterPath()
        path.addRect(x, y, width, height)
        return QGraphicsPathItem(path)

    @staticmethod
    def _note(width=80.0, height=10.0):
        item = ClippedTextGraphicsItem(
            "One\nTwo\nThree", QRectF(0.0, 0.0, width, height)
        )
        item.setTextWidth(width)
        return item

    def _hotlink(self, view, uid, item, center=(10.0, 10.0), radius=7.0):
        self._mark(view, uid, "hotlink", center)
        item.setData(0, uid)
        view._scene.addItem(item)
        link = HotlinkDto(
            uid=uid,
            bid_page_uid="page-1",
            target_view_uid="view-1",
            center_x=center[0],
            center_y=center[1],
            radius=radius,
        )
        view._hotlink_items = [*view._hotlink_items, (item, link)]
        return link

    def _handles(self, view, uid):
        view._selected_uids = {uid}
        view.update_selection_visuals(emit=False)
        return [
            (
                round(info.item.pos().x(), 6),
                round(info.item.pos().y(), 6),
                info.item.rect().width(),
                info.cursor,
            )
            for info in view._handle_infos
        ]

    def test_pending_items_fade_leave_the_selection_and_get_their_opacity_back(self):
        view = self._view()
        items = {}
        for uid, opacity in (("t1", 0.8), ("t2", 1.0), ("t3", 0.5)):
            items[uid] = self._takeoff(
                view, uid, [0, 0, 20, 0, 20, 20], self._path(0, 0, 20, 20)
            )
            items[uid].setOpacity(opacity)
        view.set_selected_uids({"t1", "t2"})
        self.assertEqual(len(view._selection_items), 2)
        calls = []
        view._on_selection_changed = lambda: calls.append("selection")
        view._update_cursor = lambda: calls.append("cursor")

        def opacities():
            return [round(items[uid].opacity(), 6) for uid in ("t1", "t2", "t3")]

        view.set_pending_mutation_uids({"t1", ""})
        self.assertEqual(view.get_pending_mutation_uids(), {"t1"})
        self.assertEqual(view._selected_uids, {"t2"})
        self.assertEqual(len(view._handle_infos), 6)
        self.assertEqual(calls, ["selection", "cursor"])
        self.assertEqual(opacities(), [0.35, 1.0, 0.5])
        view.set_pending_mutation_uids({"t1", "t3"})
        self.assertEqual(calls, ["selection", "cursor"])
        self.assertEqual(opacities(), [0.35, 1.0, 0.35])
        view._apply_pending_mutation_visual("t1")
        self.assertEqual(opacities(), [0.35, 1.0, 0.35])
        view.set_pending_mutation_uids({"t3"})
        self.assertEqual(opacities(), [0.8, 1.0, 0.35])
        items["t1"].setOpacity(0.6)
        view.set_pending_mutation_uids({"t1"})
        self.assertEqual(opacities(), [0.35, 1.0, 0.5])
        view.set_pending_mutation_uids(set())
        self.assertEqual(opacities(), [0.6, 1.0, 0.5])
        self.assertEqual(calls, ["selection", "cursor"])

    def test_the_last_selected_item_that_becomes_pending_leaves_no_handles(self):
        view = self._view()
        self._takeoff(view, "t1", [0, 0, 20, 0, 20, 20], self._path(0, 0, 20, 20))
        view.set_selected_uids({"t1"})
        self.assertEqual(len(view._handle_infos), 6)
        shown = list(view._selection_items)
        self.assertEqual({item.scene() for item in shown}, {view._scene})
        view.set_pending_mutation_uids({"t1"})
        self.assertEqual({item.scene() for item in shown}, {None})
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(view._handle_infos, [])
        self.assertEqual(view._selection_items, [])

    def test_repeated_clicks_walk_through_stacked_items_and_wrap(self):
        view = self._view()
        for uid, z in (("low", 1.0), ("top", 3.0), ("mid", 2.0)):
            self._takeoff(view, uid)
            self._add_item(view, uid, self._path(0, 0, 40, 40), z)
        here = QPointF(20.0, 20.0)
        self.assertEqual(view.find_takeoffs_at(here), ["top", "mid", "low"])
        for current, following in (
            (None, "top"),
            ("other", "top"),
            ("top", "mid"),
            ("mid", "low"),
            ("low", "top"),
        ):
            with self.subTest(current=current):
                self.assertEqual(view.find_takeoff_at(here, current), following)
        self.assertIsNone(view.find_takeoff_at(QPointF(300.0, 300.0)))
        self._mark(view, "line", "line", [200, 300, 400, 300])
        for current in (None, "line", "top"):
            with self.subTest(near="line", current=current):
                self.assertEqual(
                    view.find_takeoff_at(QPointF(300.0, 305.0), current), "line"
                )
        self.assertEqual(view.find_takeoff_at(here), "top")

    def test_hits_skip_notes_beside_their_text_and_items_without_a_uid(self):
        view = self._view()
        self._add_item(view, None, self._path(0, 0, 90, 40), 5.0)
        self._mark(view, "beside", "text", [40, 5, 80, 10])
        self._add_item(view, "beside", self._path(0, 0, 90, 40), 4.0)
        note = self._note()
        self._mark(view, "under", "text", [40, 5, 80, 10], note)
        self._add_item(view, "under", self._path(0, 0, 90, 40), 3.0)
        self._takeoff(view, "area", (), self._path(0, 0, 90, 40))
        self._add_item(view, "area", self._path(0, 0, 90, 40), 1.0)
        self._mark(view, "rect", "rect", [0, 0, 90, 40], self._path(0, 0, 90, 40))
        self.assertEqual(
            view.find_takeoffs_at(QPointF(40.0, 5.0)), ["under", "rect", "area"]
        )
        self.assertEqual(view.find_takeoffs_at(QPointF(40.0, 30.0)), ["rect", "area"])

    def test_a_note_is_hit_within_its_tolerance_when_no_item_is_there(self):
        view = self._view()
        self._mark(view, "dimension", "dimension", [500, 0, 510, 0], self._note())
        self._mark(view, "hidden", "text", [40, 5, 80, 10], self._note(), visible=False)
        self._mark(view, "note", "text", [40, 5, 80, 10], self._note())
        self.assertEqual(view.find_takeoffs_at(QPointF(83.0, 5.0)), ["note"])
        self.assertEqual(view.find_text_annotation_at(QPointF(83.0, 5.0)), "note")
        self.assertEqual(view.find_takeoffs_at(QPointF(85.0, 5.0)), [])
        self.assertIsNone(view.find_text_annotation_at(QPointF(85.0, 5.0)))
        view._selected_uids = {"dimension"}
        self.assertIsNone(view.find_selected_movable_at(QPointF(83.0, 5.0)))
        view._pending_mutation_uids = {"note"}
        self.assertEqual(view.find_takeoffs_at(QPointF(83.0, 5.0)), [])

    def test_the_empty_part_of_a_tall_note_is_not_hit(self):
        view = self._view()
        self._mark(view, "note", "text", [40, 100, 80, 200], self._note(height=200.0))
        self.assertEqual(view.find_text_annotation_at(QPointF(40.0, 5.0)), "note")
        self.assertIsNone(view.find_text_annotation_at(QPointF(40.0, 150.0)))

    def test_a_line_is_hit_within_eight_pixels_on_the_drawn_page(self):
        for page, hit_side in (
            (None, lambda away: QPointF(200.0, 100.0 + away)),
            (self.TURNED, lambda away: QPointF(200.0 + away, 200.0)),
            (self.MIRRORED, lambda away: QPointF(300.0, 100.0 + away)),
            (self.NOT_INVERTIBLE, lambda away: QPointF(200.0, 100.0 + away)),
        ):
            for zoom, reach in (
                (QTransform.fromScale(0.5, 0.5), 16.0),
                (QTransform.fromScale(2.0, 2.0), 4.0),
                (self.HALF_TURN, 8.0),
            ):
                with self.subTest(page=page, reach=reach):
                    view = self._view(page, zoom)
                    self._mark(
                        view, "hidden", "line", [100, 100, 300, 100], visible=False
                    )
                    self._mark(view, "rect", "rect", [100, 100, 300, 100])
                    self._mark(view, "short", "line", [100, 100])
                    self._mark(view, "line", "line", [100, 100, 300, 100])
                    for away, expected in (
                        (reach, "line"),
                        (-reach, "line"),
                        (reach + 0.1, None),
                        (-reach - 0.1, None),
                    ):
                        self.assertEqual(
                            view.find_linear_annotation_near(hit_side(away)), expected
                        )
        view = self._view(self.MIRRORED)
        self._mark(view, "line", "line", [100, 100, 300, 100])
        self.assertEqual(
            view.find_linear_annotation_near(QPointF(390.0, 100.0)), "line"
        )
        self.assertIsNone(view.find_linear_annotation_near(QPointF(150.0, 100.0)))

    def test_the_end_ticks_of_a_dimension_grow_with_its_font(self):
        for properties, tick_end in (
            ({"FontSize": 50}, 120.0),
            ({"FontSize": 20}, 108.0),
            ({"FontSize": 5}, 105.0),
            ({"FontSize": 0}, 105.0),
            ({"FontSize": None}, 105.0),
            ({}, 105.0),
        ):
            view = self._view()
            self._mark(
                view, "d", "dimension", [100, 100, 300, 100], properties=properties
            )
            for x in (100.0, 300.0):
                with self.subTest(properties=properties, x=x):
                    self.assertEqual(
                        view.find_linear_annotation_near(QPointF(x, tick_end + 8.0)),
                        "d",
                    )
                    self.assertIsNone(
                        view.find_linear_annotation_near(QPointF(x, tick_end + 8.1))
                    )
            self.assertIsNone(view.find_linear_annotation_near(QPointF(200.0, 108.1)))
            self.assertEqual(
                [uid for uid, _points in view._iter_ann_hits(QPointF(100.0, 100.0))],
                ["d"],
            )
        view = self._view()
        self._mark(view, "line", "line", [100, 100, 300, 100])
        self.assertIsNone(view.find_linear_annotation_near(QPointF(100.0, 110.0)))

    def test_a_note_is_hit_within_four_pixels_of_its_visible_text(self):
        for zoom, reach in (
            (QTransform.fromScale(0.5, 0.5), 8.0),
            (QTransform.fromScale(2.0, 2.0), 2.0),
            (self.HALF_TURN, 4.0),
        ):
            view = self._view(zoom=zoom)
            self._mark(view, "note", "text", [40, 5, 80, 10])
            self._add_item(view, "note", self._path(500, 500, 5, 5))
            label = self._add_item(view, "note", QGraphicsTextItem("Label"))
            label.setData(2, "condition_label")
            label.setPos(300.0, 300.0)
            self.assertIsNone(view.find_text_annotation_at(QPointF(305.0, 310.0)))
            self._add_item(view, "note", self._note())
            for x, y, hit in (
                (-reach, 5.0, True),
                (-reach - 0.1, 5.0, False),
                (80.0 + reach, 5.0, True),
                (80.1 + reach, 5.0, False),
                (40.0, -reach, True),
                (40.0, -reach - 0.1, False),
                (40.0, 10.0 + reach, True),
                (40.0, 10.1 + reach, False),
            ):
                with self.subTest(reach=reach, x=x, y=y):
                    self.assertEqual(
                        view.find_text_annotation_at(QPointF(x, y)),
                        "note" if hit else None,
                    )

    def test_a_hot_link_is_hit_on_its_drawing_and_inside_its_radius(self):
        outlined = self._path(100, 100, 20, 20)
        pen = QPen(QColor("red"))
        pen.setWidthF(10.0)
        outlined.setPen(pen)
        plain = QGraphicsRectItem(100.0, 100.0, 20.0, 20.0)
        plain.setPen(QPen(Qt.PenStyle.NoPen))
        for item, edge in ((outlined, True), (plain, False)):
            view = self._view()
            self._hotlink(view, "pending", self._path(0, 0, 400, 400))
            view._pending_mutation_uids = {"pending"}
            self._hotlink(view, None, self._path(0, 0, 400, 400))
            link = self._hotlink(view, "h", item)
            for x, y, hit in (
                (110.0, 110.0, True),
                (96.0, 110.0, edge),
                (90.0, 110.0, False),
                (10.0, 10.0, True),
                (17.0, 10.0, True),
                (10.0, 17.0, True),
                (10.0, 3.0, True),
                (17.1, 10.0, False),
                (10.0, 17.1, False),
                (14.9, 14.9, True),
                (15.0, 15.0, False),
            ):
                with self.subTest(item=type(item).__name__, x=x, y=y):
                    self.assertIs(
                        view.find_hotlink_at(QPointF(x, y)), link if hit else None
                    )
            item.setPos(50.0, 0.0)
            self.assertIs(view.find_hotlink_at(QPointF(60.0, 10.0)), link)
            self.assertIsNone(view.find_hotlink_at(QPointF(10.0, 10.0)))

    def test_only_a_selected_free_item_can_be_moved(self):
        points = {
            "note": QPointF(83.0, 205.0),
            "link": QPointF(17.0, 10.0),
            "area": QPointF(210.0, 210.0),
            "line": QPointF(100.0, 307.0),
            "dimension": QPointF(100.0, 357.0),
        }

        def view_with_marks():
            view = self._view()
            self._mark(view, "note", "text", [40, 205, 80, 10], self._note())
            view._uid_to_items["note"][0].setPos(0.0, 200.0)
            self._hotlink(view, "link", self._path(5, 5, 10, 10))
            self._takeoff(view, "area", (), self._path(200, 200, 20, 20))
            self._add_item(view, "cover", self._path(200, 200, 20, 20), 5.0)
            self._takeoff(view, "cover")
            self._mark(view, "line", "line", [0, 300, 200, 300])
            self._mark(view, "dimension", "dimension", [0, 350, 200, 350])
            return view

        for uid, point in points.items():
            with self.subTest(uid=uid):
                view = view_with_marks()
                self.assertIsNone(view.find_selected_movable_at(point))
                view._selected_uids = set(points) - {uid}
                self.assertIsNone(view.find_selected_movable_at(point))
                view._selected_uids = {uid}
                self.assertEqual(view.find_selected_movable_at(point), uid)
                self.assertIsNone(view.find_selected_movable_at(QPointF(-90.0, -90.0)))
                view._selected_uids = set(points)
                self.assertEqual(view.find_selected_movable_at(point), uid)
                view._pending_mutation_uids = {uid}
                self.assertIsNone(view.find_selected_movable_at(point))

    def test_a_selected_note_is_moved_before_the_hot_link_below_it(self):
        view = self._view()
        self._mark(view, "note", "text", [40, 5, 80, 10], self._note())
        self._hotlink(view, "link", self._path(0, 0, 80, 10))
        view._selected_uids = {"note", "link"}
        self.assertEqual(view.find_selected_movable_at(QPointF(40.0, 5.0)), "note")
        view._selected_uids = {"link"}
        self.assertEqual(view.find_selected_movable_at(QPointF(40.0, 5.0)), "link")

    def test_the_corners_of_every_box_mark(self):
        turned = [175, 50, 255, 110, 225, 150, 145, 90]
        straight = [10, 20, 110, 20, 110, 50, 10, 50]
        half_turned = [110, 50, 10, 50, 10, 20, 110, 20]
        for kind, position, expected in (
            (
                "highlight",
                [10, 20, 110, 20, 10, 50, 110, 50],
                [10, 20, 110, 20, 110, 50, 10, 50],
            ),
            (
                "highlight",
                [175, 50, 255, 110, 145, 90, 225, 150],
                turned,
            ),
            (
                "highlight",
                [
                    *(10, 20, 110, 20, 10, 50, 110, 50),
                    *(10, 60, 60, 60, 10, 90, 60, 90),
                ],
                [10, 20, 110, 20, 110, 90, 10, 90],
            ),
            ("highlight", [110, 50, 10, 20], [10, 20, 110, 20, 110, 50, 10, 50]),
            (
                "highlight",
                [50, 110, 10, 20, 50, 20, 10, 110],
                [10, 20, 50, 20, 50, 110, 10, 110],
            ),
            ("highlight", [110, 50, 10, 20, 110, 20, 10, 50, math.pi], half_turned),
            (
                "highlight",
                [225, 150, 175, 50, 255, 110, 145, 90, self.ANGLE],
                turned,
            ),
            ("rect", [110, 50, 10, 20, 110, 20, 10, 50], straight),
            ("rect", [110, 50, 10, 20, 110, 20, 10, 50, 0.0], straight),
            ("rect", [10, 50, 110, 50, 110, 20, 10, 20], straight),
            ("rect", [10, 20, 110, 20, 110, 50, 10, 50, math.inf], straight),
            ("rect", [225, 150, 175, 50, 255, 110, 145, 90, self.ANGLE], turned),
            ("rect", [145, 90, 225, 150, 255, 110, 175, 50, self.ANGLE], turned),
            (
                "rect",
                [10, 20, 10, 20, 10, 50, 10, 50],
                [10, 20, 10, 20, 10, 50, 10, 50],
            ),
            ("rect", [110, 50, 10, 20], [10, 20, 110, 20, 110, 50, 10, 50]),
            ("rect", [10, 20], []),
            ("oval", [110, 70, 10, 20], [10, 20, 110, 20, 110, 70, 10, 70]),
            ("oval", [175, 50, 225, 150, self.ANGLE], turned),
            ("oval", [10, 20, 10, 50], []),
            ("oval", [10, 20], []),
            ("line", [10, 20, 30, 40], []),
        ):
            with self.subTest(kind=kind, position=position):
                corners = SelectionManagerMixin._get_ann_corners_ost(
                    BidAnnotation(uid="a", annotation_type=kind, position=position)
                )
                self.assertEqual([round(value, 6) for value in corners], expected)

    def test_the_outline_and_handles_of_a_note_follow_its_turn_and_the_page(self):
        turned = [(175, 50), (255, 110), (225, 150), (145, 90)]
        plain = [(150, 75), (250, 75), (250, 125), (150, 125)]
        for page, angle, corners in (
            (None, 0.0, plain),
            (None, self.ANGLE, turned),
            (self.TURNED, self.ANGLE, [(300 - y, x) for x, y in turned]),
            (self.MIRRORED, self.ANGLE, [(500 - x, y) for x, y in turned]),
        ):
            with self.subTest(page=page, angle=angle):
                view = self._view(page)
                self._mark(view, "note", "text", [200, 100, 100, 50, angle])
                handles = self._handles(view, "note")
                outline = view._selection_items[0]
                self.assertEqual(
                    [(point.x(), point.y()) for point in outline.polygon()], corners
                )
                self.assertTrue(outline.transform().isIdentity())
                self.assertEqual(outline.zValue(), 14.0)
                self.assertEqual(outline.brush().style(), Qt.BrushStyle.NoBrush)
                self.assertEqual(outline.pen().widthF(), 2.0)
                self.assertTrue(outline.pen().isCosmetic())
                self.assertEqual([handle[:2] for handle in handles[:4]], corners)
        view = self._view()
        self._mark(view, "note", "text", [200, 100, 100])
        self.assertEqual(self._handles(view, "note"), [])
        self.assertEqual(view._selection_items, [])

    def test_the_borders_of_a_group_lie_on_the_items_as_they_are_drawn(self):
        corners = {
            "framed": (15.0, 27.0, 30.0, 40.0),
            "turned": (105.0, 45.0, 10.0, 20.0),
            "ellipse": (105.0, 45.0, 10.0, 20.0),
            "note": (150.0, 75.0, 100.0, 50.0),
            "rect": (10.0, 20.0, 100.0, 50.0),
            "label": (310.0, 100.0, 10.0, 80.0),
        }
        on_page = {
            "framed": (245.0, 17.0, 40.0, 30.0),
            "turned": (385.0, 55.0, 20.0, 10.0),
            "ellipse": (385.0, 55.0, 20.0, 10.0),
            "note": (175.0, 150.0, 50.0, 100.0),
            "rect": (230.0, 10.0, 50.0, 100.0),
            "label": (310.0, 100.0, 10.0, 80.0),
        }
        for page, expected in ((None, corners), (self.TURNED, on_page)):
            view = self._view(page)
            framed = self._takeoff(
                view, "framed", (), QGraphicsRectItem(10.0, 20.0, 30.0, 40.0)
            )
            framed.setPos(5.0, 7.0)
            triangle = QPainterPath()
            triangle.addPolygon(
                QPolygonF([QPointF(0, 0), QPointF(20, 0), QPointF(20, 10)])
            )
            for uid, item in (
                ("turned", QGraphicsPathItem(triangle)),
                ("ellipse", QGraphicsEllipseItem(0.0, 0.0, 20.0, 10.0)),
            ):
                item.setPen(QPen(Qt.PenStyle.NoPen))
                self._takeoff(view, uid, (), item)
                item.setPos(100.0, 50.0)
                item.setTransformOriginPoint(10.0, 5.0)
                item.setRotation(90.0)
            self._mark(view, "short", "text", [1, 2, 3])
            self._mark(view, "note", "text", [200, 100, 100, 50])
            self._mark(
                view, "rect", "rect", [10, 20, 110, 70], self._path(10, 20, 100, 50)
            )
            label = self._note()
            self._mark(view, "label", "dimension", [0, 0, 10, 0], label)
            label.setPos(320.0, 100.0)
            label.setRotation(90.0)
            label.setData(2, "dimension_label")
            if page is not None:
                for uid in ("framed", "turned", "ellipse"):
                    view._uid_to_items[uid][0].setTransform(page)
            view.set_selected_uids(set(corners) | {"short"})
            borders = {item.data(0): item for item in view._selection_items}
            self.assertEqual(len(view._selection_items), len(corners))
            for uid, border in borders.items():
                with self.subTest(page=page, uid=uid):
                    outline = (
                        border.polygon()
                        if isinstance(border, QGraphicsPolygonItem)
                        else border.path()
                    )
                    shown = border.mapToScene(outline).boundingRect()
                    self.assertEqual(
                        tuple(round(value, 6) for value in shown.getRect()),
                        expected[uid],
                    )
                    if uid in ("turned", "ellipse"):
                        drawn = view._uid_to_items[uid][0].sceneBoundingRect()
                        self.assertEqual(
                            tuple(round(value, 6) for value in drawn.getRect()),
                            expected[uid],
                        )
                    self.assertIs(border.scene(), view._scene)
                    self.assertEqual(border.pen().widthF(), 2.0)
                    self.assertTrue(border.pen().isCosmetic())
                    self.assertEqual(border.zValue(), 14.0)
                    self.assertEqual(
                        border.pen().color(),
                        QColor(128, 128, 128) if uid == "note" else QColor(255, 220, 0),
                    )
            self.assertEqual(borders["turned"].path(), triangle)
            self.assertEqual(borders["label"].data(2), "dimension_label")

    def _cursor(self, view, point, dx=0, dy=0):
        return view._resolve_select_cursor(
            view.mapFromScene(point) + QtCore.QPoint(dx, dy)
        )

    def test_the_cursor_over_a_handle_ends_two_pixels_outside_it(self):
        shapes = Qt.CursorShape
        view = self._view()
        self._takeoff(
            view, "area", [0, 0, 60, 0, 60, 60, 0, 60], self._path(0, 0, 60, 60)
        )
        self.assertEqual(len(self._handles(view, "area")), 8)
        corner, middle = QPointF(0.0, 0.0), QPointF(30.0, 0.0)
        for refused, corner_shape, inside_shape in (
            (False, shapes.SizeHorCursor, shapes.SizeAllCursor),
            (True, shapes.ForbiddenCursor, shapes.ForbiddenCursor),
        ):
            view._geometry_edit_refused = refused
            for point, dx, dy, expected in (
                (corner, 0, 0, corner_shape),
                (corner, -6, 0, corner_shape),
                (corner, -7, 0, shapes.ArrowCursor),
                (corner, 0, -6, corner_shape),
                (corner, 0, -7, shapes.ArrowCursor),
                (corner, -7, 7, shapes.ArrowCursor),
                (corner, 6, 6, corner_shape),
                (corner, 7, 7, inside_shape),
                (
                    middle,
                    0,
                    -4,
                    shapes.ForbiddenCursor if refused else shapes.SizeVerCursor,
                ),
                (middle, 0, -5, shapes.ArrowCursor),
                (middle, 0, 10, inside_shape),
            ):
                with self.subTest(refused=refused, point=point, dx=dx, dy=dy):
                    self.assertEqual(self._cursor(view, point, dx, dy), expected)

    def test_the_cursor_over_other_items_and_drawing_text(self):
        shapes = Qt.CursorShape
        view = self._view()
        self._takeoff(view, "chosen", (), self._path(150, 150, 10, 10))
        self._takeoff(view, "other", (), self._path(0, 0, 20, 20))
        self._mark(view, "note", "text", [40, 105, 80, 10], self._note())
        view._uid_to_items["note"][0].setPos(0.0, 100.0)
        self._hotlink(view, "link", self._path(95, 5, 10, 10), (100.0, 10.0))
        link_edge = QPointF(94.0, 10.0)
        self.assertEqual(view.find_takeoffs_at(link_edge), [])
        for selected in (set(), {"chosen"}):
            view._selected_uids = selected
            for run in (None, object()):
                view._pdf_text_run_at = lambda _pos, run=run: run
                for point in (QPointF(10.0, 10.0), QPointF(40.0, 105.0), link_edge):
                    with self.subTest(selected=selected, run=run, point=point):
                        self.assertEqual(self._cursor(view, point), shapes.ArrowCursor)
                with self.subTest(selected=selected, run=run):
                    self.assertEqual(
                        self._cursor(view, QPointF(-100.0, -100.0)),
                        shapes.ArrowCursor if run is None else shapes.IBeamCursor,
                    )

    def test_a_shared_corner_belongs_to_the_topmost_area(self):
        square = [100, 100, 200, 100, 200, 200, 100, 200]
        for heights, winner in (
            ({"first": 1.0, "second": 2.0}, "second"),
            ({"first": 2.0, "second": 1.0}, "first"),
            ({"first": 1.0, "second": 1.0}, "first"),
            ({"first": None, "second": 1.0}, "second"),
            ({"first": None, "second": -0.5}, "first"),
        ):
            view = self._view()
            for uid, height in heights.items():
                self._takeoff(view, uid, square)
                if height is not None:
                    self._add_item(view, uid, self._path(100, 100, 100, 100), height)
                    self._add_item(view, uid, self._path(100, 100, 100, 100), -9.0)
            with self.subTest(heights=heights):
                target = view.polygon_control_point_target_at(QPointF(96.0, 96.0))
                self.assertEqual(
                    (target.plan_item_uid, target.kind, target.vertex_index),
                    (winner, "vertex", 0),
                )
        view = self._view()
        self._takeoff(view, "listed first", square)
        self._takeoff(view, "count", square, condition="count")
        self._add_item(view, "count", self._path(100, 100, 100, 100), 9.0)
        for uid, height in (("low", 1.0), ("high", 2.0)):
            self._takeoff(view, uid, square)
            self._add_item(view, uid, self._path(100, 100, 100, 100), height)
            self._add_item(view, uid, self._path(100, 100, 100, 100), height)
        self._mark(view, "cloud", "cloud", square)
        target = view.polygon_control_point_target_at(QPointF(150.0, 104.0))
        self.assertEqual((target.plan_item_uid, target.kind), ("high", "edge"))
        self.assertEqual(
            [
                uid
                for uid, _position in view._polygon_control_point_candidates(
                    QPointF(150.0, 104.0)
                )
            ],
            ["high", "low", "listed first", "cloud"],
        )
        view = self._view()
        for uid in ("below", "drawn last"):
            self._takeoff(view, uid, square, self._path(100, 100, 100, 100))
        target = view.polygon_control_point_target_at(QPointF(104.0, 104.0))
        self.assertEqual(target.plan_item_uid, "drawn last")

    def test_the_nearest_edge_of_a_corner_wins(self):
        view = self._view()
        self._takeoff(view, "area", [0, 0, 100, 0, 100, 100, 0, 100])
        for x, y, edge, point in (
            (6.0, 7.0, 3, (0.0, 7.0)),
            (7.0, 6.0, 0, (7.0, 0.0)),
            (6.0, 6.0, 0, (6.0, 0.0)),
            (94.0, 7.0, 1, (100.0, 7.0)),
            (93.0, 94.0, 2, (93.0, 100.0)),
            (50.0, 8.0, 0, (50.0, 0.0)),
        ):
            with self.subTest(x=x, y=y):
                target = view.polygon_control_point_target_at(QPointF(x, y))
                self.assertEqual((target.kind, target.edge_index), ("edge", edge))
                self.assertEqual(
                    tuple(round(value, 9) for value in target.insert_point), point
                )
                self.assertEqual(target.vertex_index, -1)
        self.assertIsNone(view.polygon_control_point_target_at(QPointF(50.0, 8.1)))
        target = view.polygon_control_point_target_at(QPointF(100.0, 100.0))
        self.assertEqual((target.edge_index, target.insert_point), (-1, None))

    def test_the_reach_of_a_control_point_follows_the_zoom(self):
        for zoom, reach in (
            (QTransform.fromScale(0.5, 0.5), 16.0),
            (QTransform.fromScale(2.0, 2.0), 4.0),
            (self.HALF_TURN, 8.0),
        ):
            with self.subTest(reach=reach):
                view = self._view(zoom=zoom)
                self._takeoff(view, "area", [0, 0, 100, 0, 100, 100, 0, 100])
                self.assertEqual(
                    view.polygon_control_point_target_at(QPointF(-reach, 0.0)).kind,
                    "vertex",
                )
                self.assertIsNone(
                    view.polygon_control_point_target_at(QPointF(-reach - 0.1, 0.0))
                )

    def test_a_point_is_projected_onto_an_edge_and_never_past_its_ends(self):
        project = SelectionManagerMixin._project_ost_point_to_segment
        for point, edge, expected in (
            ((4.0, 3.0), (0.0, 0.0, 10.0, 0.0), (4.0, 0.0)),
            ((-5.0, 3.0), (0.0, 0.0, 10.0, 0.0), (0.0, 0.0)),
            ((15.0, 3.0), (0.0, 0.0, 10.0, 0.0), (10.0, 0.0)),
            ((13.0, 6.0), (3.0, 1.0, 23.0, 16.0), (11.8, 7.6)),
            ((13.0, 6.0), (23.0, 16.0, 3.0, 1.0), (11.8, 7.6)),
            ((3.0, 0.5), (0.0, 0.0, 0.0, 0.5), (0.0, 0.5)),
            ((3.0, 0.25), (0.0, 0.0, 0.0, 0.5), (0.0, 0.25)),
        ):
            with self.subTest(point=point, edge=edge):
                self.assertEqual(
                    tuple(round(value, 9) for value in project(*point, *edge)), expected
                )
        self.assertIsNone(project(5.0, 5.0, 2.0, 3.0, 2.0, 3.0))

    def test_only_a_free_polygon_has_control_points(self):
        square = [0, 0, 100, 0, 100, 100, 0, 100]
        corner = QPointF(0.0, 0.0)
        for name, position, condition, expected in (
            ("square", square, "area", True),
            ("triangle", square[:6], "area", True),
            ("two points", square[:4], "area", False),
            ("odd", square[:7], "area", False),
            ("line", square, "line", False),
            ("no condition", square, "gone", False),
        ):
            with self.subTest(name):
                view = self._view()
                self._takeoff(view, "t", position, condition=condition)
                target = view.polygon_control_point_target_at(corner)
                self.assertEqual(target is not None, expected)
        view = self._view()
        self._takeoff(view, "parent", square, condition="gone")
        self._takeoff(view, "hole", square, parent_uid="parent")
        self.assertIsNone(view.polygon_control_point_target_at(corner))
        view._current_takeoffs = {}
        for kind, expected in (("polygon", True), ("cloud", True), ("rect", False)):
            with self.subTest(kind=kind):
                view._current_annotations = {}
                self._mark(view, "a", kind, square)
                target = view.polygon_control_point_target_at(corner)
                self.assertEqual(target is not None, expected)
        self._mark(view, "a", "polygon", square)
        view._selection_enabled = False
        self.assertIsNone(view.polygon_control_point_target_at(corner))

    def test_the_handles_of_lines_point_along_them(self):
        shapes = Qt.CursorShape
        view = self._view()
        view._linear_geom = _CurvedGeometry()
        for position, cursor in (
            ([310, 320, 410, 420], shapes.SizeFDiagCursor),
            ([10, 120, 110, 20], shapes.SizeBDiagCursor),
            ([10, 20, 210, 30], shapes.SizeHorCursor),
            ([10, 20, 30, 220], shapes.SizeVerCursor),
        ):
            x1, y1, x2, y2 = position
            for kind in ("takeoff", "line"):
                with self.subTest(kind=kind, position=position):
                    view._current_annotations = {}
                    view._current_takeoffs = {}
                    if kind == "line":
                        self._mark(view, "l", kind, position)
                    else:
                        self._takeoff(view, "l", position, condition="line")
                    self.assertEqual(
                        self._handles(view, "l"),
                        [(x1, y1, 8.0, cursor), (x2, y2, 8.0, cursor)],
                    )
        self._takeoff(
            view, "c", [310, 320, 410, 420, 390, 340, 7], condition="line", curve=5
        )
        self.assertEqual(
            self._handles(view, "c"),
            [
                (310, 320, 8.0, shapes.SizeFDiagCursor),
                (410, 420, 8.0, shapes.SizeFDiagCursor),
                (391, 341, 8.0, shapes.SizeBDiagCursor),
            ],
        )
        view._current_page_transform = lambda: self.TURNED
        self.assertEqual(
            self._handles(view, "c"),
            [
                (-20, 310, 8.0, shapes.SizeBDiagCursor),
                (-120, 410, 8.0, shapes.SizeBDiagCursor),
                (-41, 391, 8.0, shapes.SizeFDiagCursor),
            ],
        )
        self.assertEqual(view._make_endpoint_handles([1.0, 2.0, 3.0]), [])

    def test_a_straight_ink_stroke_has_a_handle_at_each_end(self):
        view = self._view()
        stroke = _ink_item([(10.0, 20.0), (60.0, 90.0)])
        self._mark(view, "ink", "ink", [10, 20, 60, 90], stroke)
        stroke.setPos(100.0, 200.0)
        self.assertEqual(
            self._handles(view, "ink"),
            [
                (110, 220, 8.0, Qt.CursorShape.ArrowCursor),
                (160, 290, 8.0, Qt.CursorShape.ArrowCursor),
            ],
        )

    def test_the_handles_of_a_polygon_point_across_its_edges(self):
        shapes = Qt.CursorShape
        view = self._view()
        self._takeoff(view, "p", [10, 10, 110, 10, 110, 110])
        self.assertEqual(
            self._handles(view, "p"),
            [
                (10, 10, 8.0, shapes.SizeBDiagCursor),
                (110, 10, 8.0, shapes.SizeVerCursor),
                (110, 110, 8.0, shapes.SizeHorCursor),
                (60, 10, 4.0, shapes.SizeVerCursor),
                (110, 60, 4.0, shapes.SizeHorCursor),
                (60, 60, 4.0, shapes.SizeBDiagCursor),
            ],
        )
        self._mark(view, "r", "rect", [10, 20, 110, 70])
        self.assertEqual(
            self._handles(view, "r"),
            [
                (10, 20, 8.0, shapes.SizeHorCursor),
                (110, 20, 8.0, shapes.SizeVerCursor),
                (110, 70, 8.0, shapes.SizeHorCursor),
                (10, 70, 8.0, shapes.SizeVerCursor),
                (60, 20, 4.0, shapes.SizeVerCursor),
                (110, 45, 4.0, shapes.SizeHorCursor),
                (60, 70, 4.0, shapes.SizeVerCursor),
                (10, 45, 4.0, shapes.SizeHorCursor),
            ],
        )
        for info in view._handle_infos:
            self.assertEqual(info.item.zValue(), 15.0)
            self.assertEqual(info.item.brush().color(), QColor(255, 255, 255, 224))
            self.assertIs(info.item.scene(), view._scene)
            self.assertTrue(
                info.item.flags()
                & QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations
            )
            half = info.item.rect().width() / 2.0
            self.assertEqual(
                info.item.rect(), QRectF(-half, -half, 2.0 * half, 2.0 * half)
            )
        self.assertEqual(len(view._selection_items), 8)
        self._mark(view, "two", "polygon", [10, 10, 110, 10])
        self.assertEqual(len(self._handles(view, "two")), 4)
        self._mark(view, "point", "namedview", [10, 20])
        self.assertEqual(self._handles(view, "point"), [])

    def test_every_drawn_takeoff_is_selected_without_a_current_page(self):
        view = self._view()
        for uid, page, condition, area, drawn in (
            ("first", "p1", "area", "a1", True),
            ("hidden", "p1", "hidden", "a1", True),
            ("undrawn", "p1", "area", "a1", False),
            ("other area", "p1", "area", "a2", True),
            ("other page", "p2", "area", "a1", True),
            ("no page", "", "area", "a1", True),
            ("last", "p1", "area", "a1", True),
        ):
            item = self._path(0, 0, 10, 10) if drawn else None
            self._takeoff(
                view, uid, (), item, condition=condition, page_uid=page, area_uid=area
            )
        applied = []
        view.takeoff_selection_command_applied.connect(applied.append)
        everything = {"first", "other area", "other page", "no page", "last"}
        for page, area, expected in (
            (None, "a1", everything),
            (None, None, everything),
            ("p1", None, everything - {"other page"}),
            ("p1", "a1", {"first", "no page", "last"}),
        ):
            with self.subTest(page=page, area=area):
                view._current_bid_page_uid = page
                view.select_takeoffs_in_area(area)
                self.assertEqual(view._selected_uids, expected)
                self.assertEqual(applied[-1], sorted(expected))

    def test_a_view_for_marks_only_selects_visible_marks(self):
        view = self._view()
        self._takeoff(view, "t")
        self._mark(view, "line", "line", [0, 0, 10, 0], layer_uid="shown")
        self._mark(view, "off", "line", [0, 0, 10, 0], visible=False)
        self._mark(view, "layer", "line", [0, 0, 10, 0], layer_uid="hidden")
        self._mark(view, "stamp", "stamp", [0, 0, 10, 0])
        view._hidden_layer_uids = {"hidden"}
        self._takeoff(view, "dark", condition="hidden")
        self._takeoff(view, "waiting")
        view._pending_mutation_uids = {"waiting"}
        self.assertIs(view._is_selectable("waiting"), False)
        for marks_only, expected in ((True, {"line"}), (False, {"t", "line"})):
            view._annotation_only_selection = marks_only
            with self.subTest(marks_only=marks_only):
                for uid in ("t", "dark", "line", "off", "layer", "stamp", "gone"):
                    self.assertIs(view._is_selectable(uid), uid in expected, uid)

    def test_a_view_without_pdf_text_has_none_to_select(self):
        plain = _SelectionHarness(QGraphicsScene(), {}, {}, {})
        here = QPointF(1.0, 1.0)
        for result in (
            plain.select_pdf_text_at(here),
            plain._begin_pdf_text_selection(here),
            plain._update_pdf_text_selection_drag(here),
            plain._finish_pdf_text_selection_drag(),
            plain.copy_selected_pdf_text(),
            plain.has_selected_pdf_text(),
        ):
            self.assertIs(result, False)

    def test_the_holder_of_the_topmost_item_is_shown_at_the_mouse(self):
        view = self._view()
        for uid, z in (("low", 1.0), ("top", 2.0)):
            self._takeoff(view, uid)
            self._add_item(view, uid, self._path(0, 0, 40, 40), z)
        view.set_plan_item_lock_message_provider(lambda uid: f"held: {uid}")
        shown = []
        tooltip = SimpleNamespace(
            showText=lambda *args: shown.append(args),
            hideText=lambda: shown.append("hidden"),
        )
        for point in (QPointF(20.0, 20.0), QPointF(-100.0, -100.0)):
            position = view.mapFromScene(point)
            event = QHelpEvent(
                QtCore.QEvent.Type.ToolTip,
                position,
                view.viewport().mapToGlobal(position),
            )
            with patch.object(selection_manager_module, "QToolTip", tooltip):
                self.assertIsInstance(view.viewportEvent(event), bool)
            if not isinstance(shown[-1], str):
                global_position, message, widget, area = shown[-1]
                self.assertEqual(global_position, event.globalPos())
                self.assertEqual(message, "held: top")
                self.assertIs(widget, view.viewport())
                self.assertEqual(
                    area,
                    QtCore.QRect(position - QtCore.QPoint(8, 8), QtCore.QSize(16, 16)),
                )
        self.assertEqual(len(shown), 2)
        self.assertEqual(shown[-1], "hidden")

    def test_a_scene_point_is_read_in_page_units(self):
        view = self._view()
        coordinates = view._scene_builder.get_coordinate_system()
        coordinates.scale_ratio = 144.0
        coordinates.view_scale = 0.5
        for page, expected in (
            (None, (40.0, 80.0)),
            (self.TURNED, (80.0, 1160.0)),
            (self.NOT_INVERTIBLE, (40.0, 80.0)),
        ):
            view._current_page_transform = lambda page=page: page
            point = view._scene_pos_to_ost(QPointF(10.0, 20.0))
            self.assertEqual((point.x(), point.y()), expected)

    def test_clearing_the_selection_reports_it_once(self):
        view = self._view()
        self._takeoff(view, "t1", [0, 0, 20, 0, 20, 20], self._path(0, 0, 20, 20))
        self._takeoff(view, "t2", [0, 0, 20, 0, 20, 20], self._path(0, 0, 20, 20))
        self._mark(view, "line", "line", [0, 0, 10, 0], self._path(0, 0, 10, 1))
        calls = []
        view.plan_item_selection_changed.connect(
            lambda uids: calls.append(("items", sorted(uids)))
        )
        view.takeoff_selection_changed.connect(
            lambda uids: calls.append(("takeoffs", sorted(uids)))
        )
        view._leave_rotate_mode_for_selection_change = lambda: calls.append("rotate")
        view._on_selection_changed = lambda: calls.append("changed")
        view._update_cursor = lambda: calls.append("cursor")
        view.request_edit_lease = lambda: calls.append("lease")
        view.set_selected_uids({"t1", "line"})
        self.assertEqual(
            calls,
            [
                "rotate",
                "changed",
                ("items", ["line", "t1"]),
                ("takeoffs", ["t1"]),
                "lease",
                "cursor",
            ],
        )
        self.assertEqual(view.get_selected_uids(), ["line", "t1"])
        self.assertEqual(view.get_selected_takeoff_uids(), ["t1"])
        calls.clear()
        view.set_selected_uids({"line", "t1"})
        self.assertEqual(calls, ["cursor"])
        calls.clear()
        view.clear_selection()
        self.assertEqual(
            calls,
            ["rotate", "changed", ("items", []), ("takeoffs", []), "lease", "cursor"],
        )
        self.assertEqual(view._selection_items, [])
        calls.clear()
        view.clear_selection()
        self.assertEqual(calls, [])
        view.set_selected_uids({"t1", "t2"}, emit=False)
        calls.clear()
        del view._current_takeoffs["t2"]
        view.update_selection_visuals(emit=False)
        self.assertEqual(view._selected_uids, {"t1"})
        self.assertEqual(calls, ["changed"])
        view.clear_selection(emit=False)
        self.assertEqual(calls, ["changed", "rotate", "changed", "cursor"])


class SelectionOnLoadedPagesTests(input_fixtures._LoadedPlanViewFixture):
    page_options: ClassVar[dict] = {}

    def _page(self, uid="p1"):
        return dataclasses.replace(super()._page(uid), **self.page_options)

    def test_a_new_control_point_is_on_the_edge_in_page_units(self):
        for options in (
            {},
            {"rotation": 90},
            {"rotation": 180, "flip_x": True},
            {"rotation": 270, "flip_y": True},
        ):
            self.page_options = options
            view = self._loaded_view([self._area()])
            for point, edge in (
                ((500.0, 400.0), 0),
                ((600.0, 450.0), 1),
                ((450.0, 550.0), 2),
                ((400.0, 475.0), 3),
            ):
                with self.subTest(page=options, point=point):
                    target = view.polygon_control_point_target_at(
                        view._ost_to_scene_pos(*point)
                    )
                    self.assertEqual((target.kind, target.edge_index), ("edge", edge))
                    for actual, wanted in zip(target.insert_point, point, strict=True):
                        self.assertAlmostEqual(actual, wanted, places=6)
            target = view.polygon_control_point_target_at(
                view._ost_to_scene_pos(600.0, 550.0)
            )
            self.assertEqual((target.kind, target.vertex_index), ("vertex", 2))
