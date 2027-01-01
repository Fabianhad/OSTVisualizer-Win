"""The user's own plan change completing while the plan is busy.

Real TakeoffPlanView offscreen, real ViewerSyncCoordinator and its projection
pipeline, generated page data. 2026-12-17: a double-click on a text
annotation saved a tiny move, the second click opened the inline text edit,
and the move's own completion arrived during that edit. The plan refused it
as "edit in progress" although it already showed the moved annotation, so
the barrier failed, the coordinator logged "SQL changes could not be shown
(local completion)" and reloaded, and the reload dropped the lock of the
annotation the user still had selected.
"""

import logging
import os
import unittest
import uuid
from copy import deepcopy
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ost_visualizer.application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ost_visualizer.application.dtos.page_view_dto import PageViewDto
from ost_visualizer.application.dtos.remote_projection_dtos import (
    ProjectionFailureCause,
    RemoteProjectionBarrier,
)
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CALLOUT,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
)
from ost_visualizer.domain.entities.annotation_view import AnnotationView
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.coordinators.viewer_sync_coordinator import (
    ViewerSyncCoordinator,
)
from ost_visualizer.presentation.managers.detached_page_view_manager import (
    DetachedPageViewManager,
)
from ost_visualizer.presentation.services.annotation_write_coordinator import (
    AnnotationWriteCoordinator,
)
from ost_visualizer.presentation.utils.qt_lifecycle import delete_later_if_valid
from ost_visualizer.presentation.windows.annotation_view_window import (
    AnnotationViewWindow,
)
from tests.integration.surfaces.test_presentation import (
    PresentationUiState,
    SharedPageData,
    renderers,
)
from tests.presentation.components.plan_view.overlay_support import FakeColorService
from tests.presentation.coordinators.test_remote_plan_update_pipeline import (
    _ManualThreadPool,
    _QueuedBridge,
)
from tests.presentation.handlers.test_plan_view_action_handler import FakeWriteService
from tests.presentation.windows.detached_access_support import (
    FakePlanSurfaceAccessManager,
    _full_plan_surface_access,
)
from tests.presentation.windows.detached_controls_support import FakeWindowIconProvider

_ALL_KINDS = (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CALLOUT,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
)
_RETRY_LIMIT = 4


def _position(kind: str, offset: float) -> list[float]:
    if kind == ANNOTATION_TYPE_INK:
        return [10.0 + offset, 10.0 + offset, 30.0 + offset, 30.0 + offset]
    if kind in {ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD}:
        return [
            10.0 + offset,
            10.0 + offset,
            60.0 + offset,
            10.0 + offset,
            35.0 + offset,
            50.0 + offset,
        ]
    return [10.0 + offset, 10.0 + offset, 90.0 + offset, 34.0 + offset]


def _annotation(kind: str, uid: str = "42", offset: float = 0.0) -> BidAnnotation:
    properties = {}
    if kind == ANNOTATION_TYPE_TEXT:
        properties = {"Text": "Hello", "FontName": "Arial", "FontSize": 12}
    elif kind == ANNOTATION_TYPE_NAMED_VIEW:
        properties = {"Name": f"View {uid}"}
    return BidAnnotation(
        uid=uid,
        annotation_type=kind,
        page_uid="page-1",
        position=_position(kind, offset),
        color="#000000",
        width=1.0,
        properties=properties,
        visible=True,
    )


class _PageData(SharedPageData):
    def __init__(self):
        super().__init__()
        self.takeoffs = []
        self.conditions = {"c1": Condition(uid="c1", name="Wall")}

    def get_page_takeoffs(self, _page_uid):
        return self.takeoffs

    def get_all_takeoffs(self):
        return list(self.takeoffs)

    def get_bid_conditions(self):
        return self.conditions


class _Harness:
    """A plan page with the viewer that projects SQL completions onto it."""

    def __init__(self, case: unittest.TestCase, annotations=(), takeoffs=()):
        self.data = _PageData()
        self.data.annotations = list(annotations)
        self.data.takeoffs = list(takeoffs)
        self.state = PresentationUiState()
        self.state.active_page_uid = self.data.page.uid
        self.bid_ref = self.state.get_selected_bid_ref()
        self.plan = TakeoffPlanView(
            color_service=FakeColorService(), **vars(renderers())
        )
        self.plan.set_selection_enabled(True)
        self.plan.set_text_annotation_inline_edit_enabled(True)
        self.bridge = _QueuedBridge()
        self.pool = _ManualThreadPool()
        self.retries = []
        self.viewer = ViewerSyncCoordinator(
            self.state,
            None,
            FakeColorService(),
            self.data,
            self.bridge,
            plan_update_thread_pool=self.pool,
            projection_retry_scheduler=lambda _delay, retry: self.retries.append(retry),
            projection_retry_limit=_RETRY_LIMIT,
        )
        self.viewer.plan_view = self.plan
        self.viewer.update_plan_view(self.data.page.uid)
        case.addCleanup(self.close)

    def close(self):
        if self.viewer._remote_pipeline is not None:
            self.viewer.cleanup()
        self.plan.cleanup()
        self.plan.deleteLater()

    def save(self, *entities):
        """The SQL completion of the user's change hydrated into project data."""
        for entity in entities:
            rows = (
                self.data.annotations
                if isinstance(entity, BidAnnotation)
                else self.data.takeoffs
            )
            index = next(i for i, row in enumerate(rows) if row.uid == entity.uid)
            rows[index] = deepcopy(entity)

    def request(self, *, annotations=(), takeoffs=()):
        """What UIEventCoordinator does for REMOTE_PLAN_PROJECTION_REQUESTED."""
        results = []
        barrier = RemoteProjectionBarrier(
            database_id=self.bid_ref.file_path,
            runtime_generation=1,
            is_runtime_current=lambda *_args: True,
            on_complete=results.append,
        )
        token = barrier.register("main-plan")
        families = {}
        if annotations:
            families["annotations"] = tuple(
                f"{annotation.annotation_type}/{annotation.uid}"
                for annotation in annotations
            )
        if takeoffs:
            families["takeoffs"] = tuple(takeoff.uid for takeoff in takeoffs)
        accepted = self.viewer.request_remote_plan_update(
            database_id=self.bid_ref.file_path,
            runtime_generation=1,
            bid_uid=self.bid_ref.bid_uid,
            resource_uids_by_family=families,
            barrier=barrier,
            completion=token.complete,
        )
        if not accepted:
            token.complete(False)
        barrier.seal()
        return results, barrier

    def deliver(self):
        """Run the off-thread preparations and their UI-thread callbacks."""
        while self.pool.runnables or self.bridge.callbacks:
            if self.pool.runnables:
                self.pool.run_next()
            while self.bridge.callbacks:
                callback, payload = self.bridge.callbacks.pop(0)
                callback(payload)

    def retry(self, times: int = 1):
        for _ in range(times):
            pending, self.retries[:] = list(self.retries), []
            for callback in pending:
                callback()

    def shown(self, uid: str = "42"):
        return self.plan._current_annotations[uid]

    def move_on_plan(self, uid: str, offset: float):
        """The drag commit: the plan moves its own annotation in place."""
        annotation = self.shown(uid)
        annotation.position = _position(annotation.annotation_type, offset)
        return deepcopy(annotation)


class OwnCompletionDuringEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_text_edit_confirms_own_move_the_plan_already_shows(self):
        # Failed first: [False], i.e. "local completion" WARNING and a reload.
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        moved = harness.move_on_plan("42", 10.0)
        harness.save(moved)
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        results, barrier = harness.request(annotations=[moved])
        harness.deliver()
        self.assertEqual(results, [True])
        self.assertEqual(barrier.failure_cause, "")
        self.assertTrue(harness.plan.is_text_annotation_inline_edit_active())
        self.assertEqual(harness.shown().position, moved.position)
        self.assertEqual(harness.retries, [])

    def test_only_a_plan_with_the_same_layers_and_colors_counts_as_shown(self):
        for change, told in (("none", [True]), ("layer", []), ("color", [])):
            with self.subTest(change=change):
                harness = _Harness(
                    self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)]
                )
                colors = {"c1": "#ff0000"}
                harness.viewer._color_service.get_color_mapping = (
                    lambda *_args, colors=colors: ({}, dict(colors))
                )
                harness.data.hidden_layers.add("layer-1")
                harness.viewer.update_plan_view(harness.data.page.uid)
                moved = harness.move_on_plan("42", 10.0)
                harness.save(moved)
                harness.plan._selected_uids = {"42"}
                self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
                if change == "layer":
                    harness.data.hidden_layers.add("layer-2")
                elif change == "color":
                    colors["c1"] = "#00ff00"
                results, _barrier = harness.request(annotations=[moved])
                harness.deliver()
                self.assertEqual(results, told)

    def test_held_drag_confirms_own_move_for_every_kind(self):
        # Failed first for every kind: the drag still held refused the projection.
        for kind in _ALL_KINDS:
            with self.subTest(kind=kind):
                harness = _Harness(self, annotations=[_annotation(kind)])
                moved = harness.move_on_plan("42", 7.0)
                harness.save(moved)
                harness.plan._selected_uids = {"42"}
                harness.plan._drag_plan_item_uid = "42"
                results, _barrier = harness.request(annotations=[moved])
                harness.deliver()
                harness.plan._drag_plan_item_uid = None
                self.assertEqual(results, [True])
                self.assertEqual(harness.shown().position, moved.position)

    def test_takeoff_move_completing_during_a_held_drag_is_confirmed(self):
        takeoff = Takeoff(
            uid="7",
            condition_uid="c1",
            page_uid="page-1",
            position=[5.0, 5.0, 40.0, 5.0],
        )
        harness = _Harness(self, takeoffs=[takeoff])
        shown = harness.plan._current_takeoffs["7"]
        shown.position = [9.0, 9.0, 44.0, 9.0]
        harness.save(deepcopy(shown))
        harness.plan._drag_plan_item_uid = "7"
        results, _barrier = harness.request(takeoffs=[shown])
        harness.deliver()
        self.assertEqual(results, [True])

    def test_quick_release_projects_normally(self):
        # Control: no edit in progress, the projection applies as before.
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_RECT)])
        saved = _annotation(ANNOTATION_TYPE_RECT, offset=3.0)
        harness.save(saved)
        results, _barrier = harness.request(annotations=[saved])
        harness.deliver()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown().position, saved.position)

    def test_change_the_plan_does_not_show_is_applied_once_when_the_edit_ends(self):
        # Failed first: [False] at once instead of waiting for the edit.
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        saved = _annotation(ANNOTATION_TYPE_TEXT, offset=12.0)
        harness.save(saved)
        results, _barrier = harness.request(annotations=[saved])
        harness.deliver()
        self.assertEqual(results, [])
        self.assertTrue(harness.plan.is_text_annotation_inline_edit_active())
        self.assertNotEqual(harness.shown().position, saved.position)
        harness.retry()
        self.assertEqual(results, [])
        harness.plan._finish_text_annotation_edit(commit=False)
        harness.retry()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown().position, saved.position)
        self.assertEqual(harness.retries, [])
        harness.retry(3)
        self.assertEqual(results, [True])

    def test_a_newer_local_edit_is_not_overwritten_by_the_held_change(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        saved = _annotation(ANNOTATION_TYPE_TEXT, offset=12.0)
        harness.save(saved)
        results, _barrier = harness.request(annotations=[saved])
        harness.deliver()
        harness.plan._text_annotation_item("42").setPlainText("After")
        harness.plan._finish_text_annotation_edit(commit=True)
        # The handler marks the item pending while the text change is saved.
        harness.plan.set_pending_mutation_uids({"42"})
        harness.retry()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown().properties["Text"], "After")
        harness.retry(2)
        self.assertEqual(harness.shown().properties["Text"], "After")
        # The text change is saved: project data holds both changes now.
        both = deepcopy(saved)
        both.properties["Text"] = "After"
        harness.save(both)
        harness.plan.set_pending_mutation_uids(set())
        harness.retry()
        self.assertEqual(harness.shown(), both)
        self.assertEqual(harness.retries, [])

    def test_an_edit_that_does_not_end_fails_once_naming_the_edit(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        saved = _annotation(ANNOTATION_TYPE_TEXT, offset=12.0)
        harness.save(saved)
        results, barrier = harness.request(annotations=[saved])
        harness.deliver()
        harness.retry(_RETRY_LIMIT - 1)
        self.assertEqual(results, [])
        harness.retry()
        self.assertEqual(results, [False])
        self.assertEqual(barrier.failure_cause, ProjectionFailureCause.EDIT_IN_PROGRESS)
        self.assertEqual(harness.retries, [])
        self.assertTrue(harness.plan.is_text_annotation_inline_edit_active())

    def test_later_changes_join_the_held_one(self):
        harness = _Harness(
            self,
            annotations=[
                _annotation(ANNOTATION_TYPE_TEXT),
                _annotation(ANNOTATION_TYPE_RECT, uid="43"),
            ],
        )
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        first = _annotation(ANNOTATION_TYPE_TEXT, offset=12.0)
        harness.save(first)
        first_results, _barrier = harness.request(annotations=[first])
        harness.deliver()
        second = _annotation(ANNOTATION_TYPE_RECT, uid="43", offset=5.0)
        harness.save(second)
        second_results, _barrier = harness.request(annotations=[second])
        harness.deliver()
        self.assertEqual((first_results, second_results), ([], []))
        harness.plan._finish_text_annotation_edit(commit=False)
        harness.retry()
        self.assertEqual((first_results, second_results), ([True], [True]))
        self.assertEqual(harness.shown("42").position, first.position)
        self.assertEqual(harness.shown("43").position, second.position)


class OwnCompletionOverANewerPreviewTests(unittest.TestCase):
    """Two quick moves of one item: the first save returns while the second
    move's preview is still pending (the handler marks the item pending twice
    and reports its local edit until the last save is answered)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def _second_move_pending(harness, key):
        harness.plan.set_pending_mutation_uids({key})
        harness.plan.set_newer_local_edit_uids({key})

    @staticmethod
    def _second_save_settled(harness):
        harness.plan.set_pending_mutation_uids(set())
        harness.plan.set_newer_local_edit_uids(set())

    def test_an_older_save_never_shows_over_a_newer_annotation_move(self):
        # 2026-12-17: failed first for every kind: the first save's projection
        # replaced the second move's preview until the second save returned.
        for kind in _ALL_KINDS:
            with self.subTest(kind=kind):
                harness = _Harness(self, annotations=[_annotation(kind)])
                first = harness.move_on_plan("42", 10.0)
                harness.save(first)
                second = harness.move_on_plan("42", 20.0)
                self._second_move_pending(harness, "42")
                results, _barrier = harness.request(annotations=[first])
                harness.deliver()
                self.assertEqual(results, [True])
                self.assertEqual(harness.shown().position, second.position)
                harness.save(second)
                results, _barrier = harness.request(annotations=[second])
                harness.deliver()
                self._second_save_settled(harness)
                self.assertEqual(results, [True])
                self.assertEqual(harness.shown(), second)
                self.assertEqual(harness.retries, [])

    def test_an_older_save_never_shows_over_a_newer_takeoff_move(self):
        takeoff = Takeoff(
            uid="7",
            condition_uid="c1",
            page_uid="page-1",
            position=[5.0, 5.0, 40.0, 5.0],
        )
        harness = _Harness(self, takeoffs=[takeoff])
        shown = harness.plan._current_takeoffs["7"]
        shown.position = [9.0, 9.0, 44.0, 9.0]
        first = deepcopy(shown)
        harness.save(first)
        shown.position = [13.0, 13.0, 48.0, 13.0]
        second = deepcopy(shown)
        self._second_move_pending(harness, "7")
        results, _barrier = harness.request(takeoffs=[first])
        harness.deliver()
        self.assertEqual(results, [True])
        self.assertEqual(harness.plan._current_takeoffs["7"].position, second.position)
        harness.save(second)
        results, _barrier = harness.request(takeoffs=[second])
        harness.deliver()
        self._second_save_settled(harness)
        self.assertEqual(results, [True])
        self.assertEqual(harness.plan._current_takeoffs["7"].position, second.position)

    def test_an_older_save_during_a_text_edit_counts_as_shown(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        first = harness.move_on_plan("42", 10.0)
        harness.save(first)
        second = harness.move_on_plan("42", 20.0)
        self._second_move_pending(harness, "42")
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        results, _barrier = harness.request(annotations=[first])
        harness.deliver()
        self.assertEqual(results, [True])
        self.assertEqual(harness.retries, [])
        self.assertEqual(harness.shown().position, second.position)
        self.assertTrue(harness.plan.is_text_annotation_inline_edit_active())

    def test_a_drag_held_across_the_first_save_ends_on_the_newest_move(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_RECT)])
        first = harness.move_on_plan("42", 10.0)
        harness.save(first)
        harness.plan.set_pending_mutation_uids({"42"})
        harness.plan._drag_plan_item_uid = "42"
        harness.move_on_plan("42", 15.0)
        results, _barrier = harness.request(annotations=[first])
        harness.deliver()
        self.assertEqual(results, [])
        harness.plan._drag_plan_item_uid = None
        second = harness.move_on_plan("42", 20.0)
        self._second_move_pending(harness, "42")
        harness.retry()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown().position, second.position)
        harness.retry()
        self.assertEqual(harness.shown().position, second.position)
        harness.save(second)
        results, _barrier = harness.request(annotations=[second])
        harness.deliver()
        self._second_save_settled(harness)
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown(), second)
        self.assertEqual(harness.retries, [])


class _DetachedHarness:
    """A detached window on the page the main plan shows, with the manager that
    projects SQL completions onto it and the window's own geometry saves."""

    def __init__(self, case: unittest.TestCase, annotations=()):
        self.main = _Harness(case, annotations=annotations)
        self.data = self.main.data
        self.bid_ref = self.main.bid_ref
        self.bus = EventBus()
        self.view = AnnotationView(
            uid="detached",
            bid_uid=self.bid_ref.bid_uid,
            file_path=self.bid_ref.file_path,
            target_page_uid=self.data.page.uid,
        )
        self.window = AnnotationViewWindow(
            FakeWindowIconProvider(),
            self.view,
            self.bus,
            PageViewDto(page=self.data.page, bid_ref=self.bid_ref),
            FakeColorService(),
            renderers(),
            bid=self.data.bid,
            annotation_write_coordinator=AnnotationWriteCoordinator(
                SimpleNamespace(), self.data, self.bus
            ),
            navigation_source=DetachedViewNavigationSource.RESTORE,
        )
        case.addCleanup(delete_later_if_valid, self.window)
        case.addCleanup(self.window.cleanup)
        self.manager = DetachedPageViewManager(
            self.bus,
            FakeWindowIconProvider(),
            SimpleNamespace(get_active_view=lambda: self.view),
            self.data,
            Config(),
            object(),
            FakeColorService(),
            SimpleNamespace(get_thread_callback_bridge=lambda: self.main.bridge),
            FakePlanSurfaceAccessManager(_full_plan_surface_access()),
            window_factory=AnnotationViewWindow,
        )
        pipeline = self.manager._remote_plan_pipeline
        pipeline._thread_pool = self.main.pool
        pipeline._retry_scheduler = lambda _delay, retry: self.main.retries.append(
            retry
        )
        pipeline._retry_limit = _RETRY_LIMIT
        self.manager._window = self.window
        case.addCleanup(self.manager.shutdown)
        self.manager.refresh_active_view()
        self.write = FakeWriteService()
        self.window._project_write_svc = self.write
        self.plan = self.window.plan_view
        self.plan.set_selection_enabled(True)
        self.plan.set_text_annotation_inline_edit_enabled(True)

    def shown(self, uid: str = "42"):
        return self.plan._current_annotations[uid]

    def move(self, uid: str, offset: float):
        """A drag released in the detached window: the plan moves the annotation
        in place and the window queues its save; returns the moved annotation
        and the save's completion."""
        annotation = self.shown(uid)
        old_position = list(annotation.position)
        annotation.position = _position(annotation.annotation_type, offset)
        self.window._queue_sql_annotation_geometry(
            self.bid_ref.file_path,
            [
                (
                    uid,
                    annotation.annotation_type,
                    old_position,
                    list(annotation.position),
                )
            ],
        )
        return deepcopy(annotation), self.write.queued_geometry[-1][3]

    def request(self):
        """What UIEventCoordinator publishes for the save's completion."""
        results = []
        barrier = RemoteProjectionBarrier(
            database_id=self.bid_ref.file_path,
            runtime_generation=1,
            is_runtime_current=lambda *_args: True,
            on_complete=results.append,
        )
        self.manager._on_remote_plan_projection_requested(
            database_id=self.bid_ref.file_path,
            bid_uid=self.bid_ref.bid_uid,
            runtime_generation=1,
            families=("annotations",),
            condition_changed_fields=None,
            condition_change_operations=(),
            areas_changed=False,
            barrier=barrier,
            affected_page_uids_by_family={"annotations": (self.data.page.uid,)},
        )
        barrier.seal()
        return results

    def committed(self):
        return self.result(MutationOutcomeStatus.COMMITTED)

    def result(self, outcome: MutationOutcomeStatus):
        return QueuedMutationResult(
            database_id=self.bid_ref.file_path,
            runtime_generation=1,
            operation_id=uuid.uuid4().hex,
            outcome_status=outcome,
        )


class DetachedOwnCompletionOverANewerPreviewTests(unittest.TestCase):
    """Two quick moves of one annotation in a detached window (users edit only
    annotations there): the first save returns while the second move's
    preview is still pending."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _first_save_returns(self, harness, first, done_first):
        harness.main.save(first)
        results = harness.request()
        harness.main.deliver()
        done_first(harness.committed())
        return results

    def _second_save_returns(self, harness, second, done_second):
        harness.main.save(second)
        results = harness.request()
        harness.main.deliver()
        done_second(harness.committed())
        return results

    def test_an_older_save_never_shows_over_a_newer_detached_move(self):
        for kind in _ALL_KINDS:
            with (
                self.subTest(kind=kind),
                self.assertNoLogs(level=logging.WARNING),
            ):
                harness = _DetachedHarness(self, annotations=[_annotation(kind)])
                first, done_first = harness.move("42", 10.0)
                second, done_second = harness.move("42", 20.0)
                results = self._first_save_returns(harness, first, done_first)
                self.assertEqual(results, [True])
                self.assertEqual(harness.shown().position, second.position)
                self.assertEqual(harness.plan.get_pending_mutation_uids(), {"42"})
                results = self._second_save_returns(harness, second, done_second)
                self.assertEqual(results, [True])
                self.assertEqual(harness.shown(), second)
                self.assertEqual(harness.plan.get_pending_mutation_uids(), set())
                self.assertEqual(harness.main.retries, [])

    def test_the_main_plan_on_the_same_page_follows_each_save_in_order(self):
        with self.assertNoLogs(level=logging.WARNING):
            harness = _DetachedHarness(
                self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
            )
            first, done_first = harness.move("42", 10.0)
            second, done_second = harness.move("42", 20.0)
            harness.main.save(first)
            main_results, _barrier = harness.main.request(annotations=[first])
            detached_results = harness.request()
            harness.main.deliver()
            done_first(harness.committed())
            self.assertEqual((main_results, detached_results), ([True], [True]))
            self.assertEqual(harness.main.shown().position, first.position)
            self.assertEqual(harness.shown().position, second.position)
            harness.main.save(second)
            main_results, _barrier = harness.main.request(annotations=[second])
            detached_results = harness.request()
            harness.main.deliver()
            done_second(harness.committed())
            self.assertEqual((main_results, detached_results), ([True], [True]))
            self.assertEqual(harness.main.shown(), second)
            self.assertEqual(harness.shown(), second)
            self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_an_older_save_during_a_detached_text_edit_counts_as_shown(self):
        # An item with a pending save cannot be selected, so the edit is on
        # another text annotation while the moved one's two saves are pending.
        harness = _DetachedHarness(
            self,
            annotations=[
                _annotation(ANNOTATION_TYPE_TEXT),
                _annotation(ANNOTATION_TYPE_TEXT, uid="43", offset=60.0),
            ],
        )
        first, done_first = harness.move("42", 10.0)
        second, done_second = harness.move("42", 20.0)
        harness.plan.set_selected_uids({"43"})
        self.assertTrue(harness.plan._begin_text_annotation_edit("43"))
        results = self._first_save_returns(harness, first, done_first)
        self.assertEqual(results, [True])
        self.assertEqual(harness.main.retries, [])
        self.assertEqual(harness.shown().position, second.position)
        self.assertTrue(harness.plan.is_text_annotation_inline_edit_active())
        results = self._second_save_returns(harness, second, done_second)
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown(), second)
        self.assertTrue(harness.plan.is_text_annotation_inline_edit_active())
        self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_a_drag_held_across_the_first_save_ends_on_the_newest_detached_move(self):
        harness = _DetachedHarness(
            self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
        )
        first, done_first = harness.move("42", 10.0)
        harness.plan._drag_plan_item_uid = "42"
        harness.shown().position = _position(ANNOTATION_TYPE_RECT, 15.0)
        harness.main.save(first)
        results = harness.request()
        harness.main.deliver()
        done_first(harness.committed())
        self.assertEqual(results, [True])
        dragged = _position(ANNOTATION_TYPE_RECT, 15.0)
        self.assertEqual(harness.shown().position, dragged)
        harness.plan._drag_plan_item_uid = None
        harness.shown().position = _position(ANNOTATION_TYPE_RECT, 10.0)
        second, done_second = harness.move("42", 20.0)
        harness.main.retry()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown().position, second.position)
        results = self._second_save_returns(harness, second, done_second)
        harness.main.retry()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown(), second)
        self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_two_rejected_detached_moves_end_on_the_saved_position(self):
        # 2026-12-17, hunt seeds 880 and 4720: each failed save restored its own
        # old position, so the first save's failure showed the original over
        # the second move, and the second one's then showed the first move,
        # which was never saved.
        for outcome in (
            MutationOutcomeStatus.CONFLICT,
            MutationOutcomeStatus.CANCELLED_BEFORE_START,
        ):
            with self.subTest(outcome=outcome):
                harness = _DetachedHarness(
                    self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
                )
                original = deepcopy(harness.shown())
                _first, done_first = harness.move("42", 10.0)
                second, done_second = harness.move("42", 20.0)
                done_first(harness.result(outcome))
                self.assertEqual(harness.shown().position, second.position)
                self.assertEqual(harness.plan.get_pending_mutation_uids(), {"42"})
                done_second(harness.result(outcome))
                self.assertEqual(harness.shown().position, original.position)
                self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_a_rejected_first_move_keeps_the_newer_detached_move(self):
        harness = _DetachedHarness(
            self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
        )
        _first, done_first = harness.move("42", 10.0)
        second, done_second = harness.move("42", 20.0)
        done_first(harness.result(MutationOutcomeStatus.CONFLICT))
        self.assertEqual(harness.shown().position, second.position)
        results = self._second_save_returns(harness, second, done_second)
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown(), second)
        self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_a_rejected_second_move_returns_to_the_saved_first_move(self):
        harness = _DetachedHarness(
            self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
        )
        first, done_first = harness.move("42", 10.0)
        _second, done_second = harness.move("42", 20.0)
        results = self._first_save_returns(harness, first, done_first)
        self.assertEqual(results, [True])
        done_second(harness.result(MutationOutcomeStatus.CONFLICT))
        self.assertEqual(harness.shown().position, first.position)
        self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_a_cancelled_newest_move_returns_to_the_older_saved_moves(self):
        # Hunt seed 4720: a reload cancels the newest queued move while the
        # older ones are still in flight; they commit later without a
        # projection the plan shows, so the plan must not stay on the
        # cancelled move.
        harness = _DetachedHarness(
            self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
        )
        _first, done_first = harness.move("42", 10.0)
        second, done_second = harness.move("42", 20.0)
        _third, done_third = harness.move("42", 30.0)
        done_third(harness.result(MutationOutcomeStatus.CANCELLED_BEFORE_START))
        done_first(harness.committed())
        self.assertEqual(harness.plan.get_pending_mutation_uids(), {"42"})
        done_second(harness.committed())
        self.assertEqual(harness.shown().position, second.position)
        self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_a_cancelled_move_started_from_a_reloaded_position_keeps_the_saved_move(
        self,
    ):
        # Hunt seed 722: a reload read the saved state while the first save
        # ran, so the second drag started from the position before the first
        # move; the reload cancelled the second save and the first committed.
        harness = _DetachedHarness(
            self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
        )
        start = list(harness.shown().position)
        first, done_first = harness.move("42", 10.0)
        harness.shown().position = list(start)
        _second, done_second = harness.move("42", 20.0)
        done_second(harness.result(MutationOutcomeStatus.CANCELLED_BEFORE_START))
        done_first(harness.committed())
        self.assertEqual(harness.shown().position, first.position)
        self.assertEqual(harness.plan.get_pending_mutation_uids(), set())

    def test_closing_the_window_mid_save_finishes_quietly(self):
        with self.assertNoLogs(level=logging.WARNING):
            harness = _DetachedHarness(
                self, annotations=[_annotation(ANNOTATION_TYPE_RECT)]
            )
            first, done_first = harness.move("42", 10.0)
            second, done_second = harness.move("42", 20.0)
            harness.window.close()
            first_results = self._first_save_returns(harness, first, done_first)
            second_results = self._second_save_returns(harness, second, done_second)
            self.assertNotIn(False, first_results + second_results)
            self.assertEqual(harness.main.retries, [])


class OwnCompletionSupersededTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_second_move_completing_while_the_first_is_prepared(self):
        # Failed first: the first completion reported [False] (reload).
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_RECT)])
        first = _annotation(ANNOTATION_TYPE_RECT, offset=4.0)
        harness.save(first)
        first_results, _barrier = harness.request(annotations=[first])
        second = _annotation(ANNOTATION_TYPE_RECT, offset=8.0)
        harness.save(second)
        second_results, _barrier = harness.request(annotations=[second])
        harness.deliver()
        self.assertEqual((first_results, second_results), ([True], [True]))
        self.assertEqual(harness.shown().position, second.position)

    def test_undo_after_a_move_both_complete_during_a_text_edit(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        original = deepcopy(harness.shown())
        moved = harness.move_on_plan("42", 6.0)
        harness.save(moved)
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        move_results, _barrier = harness.request(annotations=[moved])
        harness.deliver()
        harness.plan._finish_text_annotation_edit(commit=False)
        undone = harness.move_on_plan("42", 0.0)
        self.assertEqual(undone, original)
        harness.save(undone)
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        undo_results, _barrier = harness.request(annotations=[undone])
        harness.deliver()
        self.assertEqual((move_results, undo_results), ([True], [True]))
        self.assertEqual(harness.shown(), original)

    def test_local_refresh_while_the_completion_is_prepared(self):
        # Failed first: the local refresh superseded it and it reported [False].
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_RECT)])
        saved = _annotation(ANNOTATION_TYPE_RECT, offset=4.0)
        harness.save(saved)
        results, _barrier = harness.request(annotations=[saved])
        harness.viewer.update_plan_view(harness.data.page.uid)
        harness.deliver()
        self.assertEqual(results, [True])
        self.assertEqual(harness.shown().position, saved.position)

    def test_page_switch_while_the_completion_is_prepared(self):
        # Failed first: [False]. The page it changed is no longer shown and
        # loads from project data when it is shown again.
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_RECT)])
        saved = _annotation(ANNOTATION_TYPE_RECT, offset=4.0)
        harness.save(saved)
        results, _barrier = harness.request(annotations=[saved])
        harness.state.active_page_uid = "page-2"
        harness.viewer.update_plan_view("page-2")
        harness.deliver()
        self.assertEqual(results, [True])

    def test_page_switch_while_the_completion_is_held(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_TEXT)])
        harness.plan._selected_uids = {"42"}
        self.assertTrue(harness.plan._begin_text_annotation_edit("42"))
        saved = _annotation(ANNOTATION_TYPE_TEXT, offset=12.0)
        harness.save(saved)
        results, _barrier = harness.request(annotations=[saved])
        harness.deliver()
        harness.plan._finish_text_annotation_edit(commit=False)
        harness.state.active_page_uid = "page-2"
        harness.viewer.update_plan_view("page-2")
        harness.retry()
        self.assertEqual(results, [True])

    def test_a_new_session_still_fails_the_stale_completion(self):
        harness = _Harness(self, annotations=[_annotation(ANNOTATION_TYPE_RECT)])
        saved = _annotation(ANNOTATION_TYPE_RECT, offset=4.0)
        harness.save(saved)
        results = []
        current = [True]
        barrier = RemoteProjectionBarrier(
            database_id=harness.bid_ref.file_path,
            runtime_generation=1,
            is_runtime_current=lambda *_args: current[0],
            on_complete=results.append,
        )
        token = barrier.register("main-plan")
        harness.viewer.request_remote_plan_update(
            database_id=harness.bid_ref.file_path,
            runtime_generation=1,
            bid_uid=harness.bid_ref.bid_uid,
            resource_uids_by_family={"annotations": ("rect/42",)},
            barrier=barrier,
            completion=token.complete,
        )
        barrier.seal()
        current[0] = False
        harness.deliver()
        self.assertEqual(results, [False])
        self.assertEqual(barrier.failure_cause, ProjectionFailureCause.SESSION_CHANGED)


if __name__ == "__main__":
    unittest.main()
