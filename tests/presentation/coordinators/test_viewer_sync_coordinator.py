import os
import threading
import unittest
from types import SimpleNamespace

from ost_visualizer.application.dtos.remote_projection_dtos import (
    ProjectionFailureCause,
    RemoteProjectionBarrier,
)
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.coordinators.viewer_sync_coordinator import (
    ViewerSyncCoordinator,
)
from ost_visualizer.presentation.managers.ui_access_manager import Feature
from ost_visualizer.presentation.texts import (
    REMOTE_PLAN_UPDATE_PIPELINE_LOG_THE_PLAN_WILL_SHOW_A_DATABASE_CHANGE,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.presentation.components.plan_view.overlay_support import (
    FakeColorService,
    FakePlanView,
    FakeProjectData,
    FakeUiState,
    overlay_refresh_call_options,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _QueuedBridge:
    def __init__(self) -> None:
        self.callbacks = []

    def dispatch(self, callback, payload) -> None:
        self.callbacks.append((callback, payload))


class _ThreadPool:
    def __init__(self) -> None:
        self.threads = []

    def start(self, runnable) -> None:
        worker = threading.Thread(target=runnable.run)
        self.threads.append(worker)
        worker.start()

    def finish(self) -> None:
        for worker in self.threads:
            worker.join(timeout=2.0)


class _ManualThreadPool:
    def __init__(self) -> None:
        self.runnables = []

    def start(self, runnable) -> None:
        self.runnables.append(runnable)

    def run_next(self) -> None:
        self.runnables.pop(0).run()


class _ViewerState:
    def __init__(self) -> None:
        self.active_page_uid = "page-1"
        self.place_condition_uid = None
        self.place_condition_uids = []
        self.state = SimpleNamespace(
            display_mode_2d="condition", grayscale_enabled=False
        )
        self.bid_ref = BidRef("sql-db", "bid-1")

    def get_selected_bid_ref(self):
        return self.bid_ref


class _ViewerProjectData:
    def __init__(self) -> None:
        self.page = Page(uid="page-1", name="Page 1")
        self.takeoff = SimpleNamespace(
            uid="takeoff-1", condition_uid="condition-1", page_uid="page-1"
        )

    def get_page(self, page_uid):
        return self.page if page_uid == self.page.uid else None

    def get_bid_conditions(self):
        return {"condition-1": SimpleNamespace(uid="condition-1")}

    def get_page_takeoffs(self, _page_uid):
        return [self.takeoff]

    def get_page_annotations(self, _page_uid):
        return [
            SimpleNamespace(uid="annotation-1", annotation_type="Text", visible=True)
        ]

    def get_page_area_selections(self):
        return {}

    def get_hidden_layer_uids(self):
        return set()

    def get_bid(self, _bid_ref):
        return SimpleNamespace(takeoff_increments=2.0, measure_base=0)

    def get_all_pages(self):
        return [self.page]


class _ViewerPlan:
    def __init__(self) -> None:
        self.current_page_uid = "page-1"
        self.refresh_threads = []
        self.refreshes = 0
        self.blocks_remote_projection = False
        self.last_refresh_payload = None
        self.shows_incoming_state = False
        self.marker = 0
        self.pending_mutations = False

    def refresh_current_page_overlays(self, *args, **call_options):
        self.refresh_threads.append(threading.get_ident())
        self.refreshes += 1
        self.last_refresh_payload = overlay_refresh_call_options(*args, **call_options)
        return True

    def set_snap_settings(self, *_settings):
        pass

    def prefetch_nearby_pages(self, *_args):
        pass

    def has_active_remote_projection_blocker(self):
        return self.blocks_remote_projection

    def shows_overlay_state(self, *_args, **_options):
        return self.shows_incoming_state

    def overlay_state_marker(self):
        return self.marker

    def has_pending_mutations(self):
        return self.pending_mutations

    def clear(self):
        pass


class ViewerRemotePlanUpdateTests(unittest.TestCase):
    def _barrier(self, database_id="sql-db", runtime_generation=2, is_current=True):
        return RemoteProjectionBarrier(
            database_id=database_id,
            runtime_generation=runtime_generation,
            is_runtime_current=lambda _database_id, _generation: is_current,
            on_complete=lambda _success: None,
        )

    def _request_takeoffs(self, viewer, completed, takeoff_uids, barrier=None):
        return viewer.request_remote_plan_update(
            database_id="sql-db",
            runtime_generation=2,
            bid_uid="bid-1",
            resource_uids_by_family={"takeoffs": tuple(takeoff_uids)},
            barrier=barrier or self._barrier(),
            completion=completed.append,
        )

    def _make_viewer(self, pool=None):
        bridge = _QueuedBridge()
        pool = _ThreadPool() if pool is None else pool
        preparation_threads = []

        class ColorService:
            def get_color_mapping(self, *_args):
                preparation_threads.append(threading.get_ident())
                return {}, {"condition-1": "#000000"}

        state = _ViewerState()
        self.retries = []
        viewer = ViewerSyncCoordinator(
            ui_state_manager=state,
            ui_access_manager=None,
            color_service=ColorService(),
            project_data=_ViewerProjectData(),
            callback_bridge=bridge,
            plan_update_thread_pool=pool,
            projection_retry_scheduler=lambda _delay, retry: self.retries.append(retry),
            projection_retry_limit=3,
        )
        viewer.plan_view = _ViewerPlan()
        return viewer, state, bridge, pool, preparation_threads

    def _retry(self):
        pending, self.retries[:] = list(self.retries), []
        for retry in pending:
            retry()

    def test_remote_preparation_is_off_thread_and_projection_is_on_callback_thread(
        self,
    ):
        viewer, _state, bridge, pool, preparation_threads = self._make_viewer()
        caller_thread = threading.get_ident()
        completed = []
        barrier = RemoteProjectionBarrier(
            database_id="sql-db",
            runtime_generation=2,
            is_runtime_current=lambda _database_id, _generation: True,
            on_complete=lambda _success: None,
        )
        self.assertTrue(
            viewer.request_remote_plan_update(
                database_id="sql-db",
                runtime_generation=2,
                bid_uid="bid-1",
                resource_uids_by_family={"takeoffs": ("takeoff-1",)},
                barrier=barrier,
                completion=completed.append,
            )
        )
        pool.finish()
        self.assertEqual(viewer.plan_view.refreshes, 0)
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(len(preparation_threads), 1)
        self.assertNotEqual(preparation_threads[0], caller_thread)
        self.assertEqual(viewer.plan_view.refresh_threads, [caller_thread])
        self.assertEqual(viewer.plan_view.refreshes, 1)
        payload = viewer.plan_view.last_refresh_payload
        self.assertEqual(payload["color_map"], {"condition-1": "#000000"})
        self.assertEqual(payload["changed_takeoff_uids"], ["takeoff-1"])
        self.assertEqual(payload["bid_ref"], BidRef("sql-db", "bid-1"))
        self.assertIs(payload["page"], viewer._project_data.page)
        self.assertEqual(completed, [True])
        viewer.cleanup()

    def test_page_switch_confirms_worker_result_without_applying_it(self):
        viewer, state, bridge, pool, _threads = self._make_viewer()
        completed = []
        barrier = RemoteProjectionBarrier(
            database_id="sql-db",
            runtime_generation=2,
            is_runtime_current=lambda _database_id, _generation: True,
            on_complete=lambda _success: None,
        )
        viewer.request_remote_plan_update(
            database_id="sql-db",
            runtime_generation=2,
            bid_uid="bid-1",
            resource_uids_by_family={"takeoffs": ("takeoff-1",)},
            barrier=barrier,
            completion=completed.append,
        )
        pool.finish()
        state.active_page_uid = "page-2"
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        # 2026-12-17: the changed page is no longer shown and loads from
        # project data when it is shown again, so this is not a failure (it
        # used to report False, which started a reload).
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [True])
        viewer.cleanup()

    def test_request_rejects_barrier_for_a_different_database(self):
        viewer, _state, _bridge, pool, _threads = self._make_viewer()
        completed = []
        barrier = RemoteProjectionBarrier(
            database_id="other-db",
            runtime_generation=2,
            is_runtime_current=lambda _database_id, _generation: True,
            on_complete=lambda _success: None,
        )
        self.assertFalse(
            viewer.request_remote_plan_update(
                database_id="sql-db",
                runtime_generation=2,
                bid_uid="bid-1",
                resource_uids_by_family={"takeoffs": ("takeoff-1",)},
                barrier=barrier,
                completion=completed.append,
            )
        )
        self.assertEqual(pool.threads, [])
        self.assertEqual(completed, [])
        viewer.cleanup()

    def test_active_local_edit_holds_the_remote_result_until_it_ends(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        viewer.plan_view.blocks_remote_projection = True
        completed = []
        barrier = RemoteProjectionBarrier(
            database_id="sql-db",
            runtime_generation=2,
            is_runtime_current=lambda _database_id, _generation: True,
            on_complete=lambda _success: None,
        )
        viewer.request_remote_plan_update(
            database_id="sql-db",
            runtime_generation=2,
            bid_uid="bid-1",
            resource_uids_by_family={"takeoffs": ("takeoff-1",)},
            barrier=barrier,
            completion=completed.append,
        )
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        # 2026-12-17: the refusal failed the barrier and the coordinator
        # reloaded; now the change waits for the edit and is applied once.
        with self.assertLogs(
            "ost_visualizer.presentation.coordinators.remote_plan_update_pipeline",
            level="INFO",
        ) as logged:
            callback(payload)
        self.assertEqual(
            [record.getMessage() for record in logged.records],
            [REMOTE_PLAN_UPDATE_PIPELINE_LOG_THE_PLAN_WILL_SHOW_A_DATABASE_CHANGE],
        )
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [])
        self._retry()
        self.assertEqual((viewer.plan_view.refreshes, completed), (0, []))
        viewer.plan_view.blocks_remote_projection = False
        self._retry()
        self.assertEqual(viewer.plan_view.refreshes, 1)
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["changed_takeoff_uids"],
            ["takeoff-1"],
        )
        self.assertEqual(completed, [True])
        self.assertEqual(self.retries, [])
        self.assertEqual(barrier.failure_cause, "")
        viewer.cleanup()

    def test_active_local_edit_confirms_a_result_the_plan_already_shows(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        viewer.plan_view.blocks_remote_projection = True
        viewer.plan_view.shows_incoming_state = True
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [True])
        self.assertEqual(self.retries, [])
        viewer.cleanup()

    def test_an_edit_that_outlasts_the_retries_fails_with_its_cause(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        viewer.plan_view.blocks_remote_projection = True
        completed = []
        barrier = self._barrier()
        self._request_takeoffs(viewer, completed, ["takeoff-1"], barrier)
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self._retry()
        self._retry()
        self.assertEqual(completed, [])
        self._retry()
        self.assertEqual(completed, [False])
        self.assertEqual(barrier.failure_cause, ProjectionFailureCause.EDIT_IN_PROGRESS)
        self.assertEqual((viewer.plan_view.refreshes, self.retries), (0, []))
        viewer.cleanup()

    def test_a_newer_local_edit_waits_until_its_own_save_settles(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        viewer.plan_view.blocks_remote_projection = True
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        viewer.plan_view.blocks_remote_projection = False
        viewer.plan_view.marker = 1
        viewer.plan_view.pending_mutations = True
        self._retry()
        self.assertEqual((completed, viewer.plan_view.refreshes), ([True], 0))
        viewer.plan_view.pending_mutations = False
        self._retry()
        self.assertEqual((completed, viewer.plan_view.refreshes), ([True], 1))
        self.assertEqual(self.retries, [])
        viewer.cleanup()

    def test_cleanup_fails_a_held_result_as_closed(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        viewer.plan_view.blocks_remote_projection = True
        completed = []
        barrier = self._barrier()
        self._request_takeoffs(viewer, completed, ["takeoff-1"], barrier)
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        viewer.cleanup()
        self.assertEqual(completed, [False])
        self.assertEqual(barrier.failure_cause, ProjectionFailureCause.SURFACE_CLOSED)
        self._retry()
        self.assertEqual(completed, [False])

    def test_annotation_resource_identity_uses_targeted_uid_and_type(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        completed = []
        barrier = RemoteProjectionBarrier(
            database_id="sql-db",
            runtime_generation=2,
            is_runtime_current=lambda _database_id, _generation: True,
            on_complete=lambda _success: None,
        )
        viewer.request_remote_plan_update(
            database_id="sql-db",
            runtime_generation=2,
            bid_uid="bid-1",
            resource_uids_by_family={"annotations": ("Text/annotation-1",)},
            barrier=barrier,
            completion=completed.append,
        )
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["changed_annotation_uids"],
            ["annotation-1"],
        )
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["changed_annotation_types"],
            ["Text"],
        )
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["changed_takeoff_uids"], []
        )
        self.assertEqual(completed, [True])
        viewer.cleanup()

    def test_changed_annotation_types_are_kept_or_read_from_the_page(self):
        for name, uid, given, expected in (
            ("given", "annotation-1", ["Rectangle"], ["Rectangle"]),
            ("read from the page", "annotation-1", None, ["Text"]),
            ("no longer on the page", "deleted", None, []),
        ):
            with self.subTest(name):
                viewer, _state, _bridge, _pool, _threads = self._make_viewer()
                viewer.update_plan_view(
                    "page-1",
                    changed_annotation_uids=[uid],
                    changed_annotation_types=given,
                )
                payload = viewer.plan_view.last_refresh_payload
                self.assertEqual(payload["changed_annotation_uids"], [uid])
                self.assertEqual(payload["changed_annotation_types"], expected)
                viewer.cleanup()

    def test_annotation_coalescing_preserves_uid_type_pairs(self):
        viewer, _state, _bridge, _pool, _threads = self._make_viewer()
        previous = viewer._capture_plan_update(
            "page-1",
            changed_annotation_uids=["z-annotation"],
            changed_annotation_types=["Alpha"],
        )
        current = viewer._capture_plan_update(
            "page-1",
            changed_annotation_uids=["a-annotation"],
            changed_annotation_types=["Zulu"],
        )
        merged = viewer._coalesce_remote_plan_updates(previous, current)
        self.assertEqual(
            set(
                zip(
                    merged.changed_annotation_uids,
                    merged.changed_annotation_types,
                    strict=False,
                )
            ),
            {("z-annotation", "Alpha"), ("a-annotation", "Zulu")},
        )
        viewer.cleanup()

    def test_pending_different_context_is_rejected_not_acknowledged(self):
        bridge = _QueuedBridge()
        pool = _ManualThreadPool()

        class ColorService:
            def get_color_mapping(self, *_args):
                return {}, {"condition-1": "#000000"}

        state = _ViewerState()
        viewer = ViewerSyncCoordinator(
            ui_state_manager=state,
            ui_access_manager=None,
            color_service=ColorService(),
            project_data=_ViewerProjectData(),
            callback_bridge=bridge,
            plan_update_thread_pool=pool,
        )
        viewer.plan_view = _ViewerPlan()
        completions = {"first": [], "superseded": [], "current": []}

        def barrier(database_id):
            return RemoteProjectionBarrier(
                database_id=database_id,
                runtime_generation=2,
                is_runtime_current=lambda _database_id, _generation: True,
                on_complete=lambda _success: None,
            )

        viewer.request_remote_plan_update(
            database_id="sql-db",
            runtime_generation=2,
            bid_uid="bid-1",
            resource_uids_by_family={"takeoffs": ("takeoff-1",)},
            barrier=barrier("sql-db"),
            completion=completions["first"].append,
        )
        viewer.request_remote_plan_update(
            database_id="sql-db",
            runtime_generation=2,
            bid_uid="bid-1",
            resource_uids_by_family={"takeoffs": ("takeoff-2",)},
            barrier=barrier("sql-db"),
            completion=completions["superseded"].append,
        )
        state.bid_ref = BidRef("other-db", "bid-2")
        viewer.request_remote_plan_update(
            database_id="other-db",
            runtime_generation=2,
            bid_uid="bid-2",
            resource_uids_by_family={"takeoffs": ("takeoff-3",)},
            barrier=barrier("other-db"),
            completion=completions["current"].append,
        )
        self.assertEqual(completions["superseded"], [False])
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(completions["first"], [False])
        self.assertEqual(completions["current"], [True])
        self.assertEqual(completions["superseded"], [False])
        self.assertEqual(viewer.plan_view.refreshes, 1)
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["changed_takeoff_uids"],
            ["takeoff-3"],
        )
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["bid_ref"],
            BidRef("other-db", "bid-2"),
        )
        self.assertEqual(bridge.callbacks, [])
        self.assertEqual(pool.runnables, [])
        viewer.cleanup()

    def test_pending_same_context_updates_coalesce_into_one_projection(self):
        pool = _ManualThreadPool()
        viewer, _state, bridge, _pool, _threads = self._make_viewer(pool)
        completions = {"first": [], "second": [], "third": []}
        self._request_takeoffs(viewer, completions["first"], ["takeoff-1"])
        self._request_takeoffs(viewer, completions["second"], ["takeoff-2"])
        self._request_takeoffs(viewer, completions["third"], ["takeoff-3"])
        self.assertEqual(completions, {"first": [], "second": [], "third": []})
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        # 2026-12-17: the superseded first update used to report False, so
        # two quick moves reloaded; it now completes with the newer one.
        self.assertEqual(completions["first"], [])
        self.assertEqual(viewer.plan_view.refreshes, 0)
        pool.run_next()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(completions["first"], [True])
        self.assertEqual(completions["second"], [True])
        self.assertEqual(completions["third"], [True])
        self.assertEqual(viewer.plan_view.refreshes, 1)
        self.assertEqual(
            viewer.plan_view.last_refresh_payload["changed_takeoff_uids"],
            ["takeoff-1", "takeoff-2", "takeoff-3"],
        )
        self.assertEqual(pool.runnables, [])
        viewer.cleanup()

    def test_takeoff_coalescing_unions_changed_uids(self):
        viewer, _state, _bridge, _pool, _threads = self._make_viewer()
        previous = viewer._capture_plan_update(
            "page-1", changed_takeoff_uids=["takeoff-b", "takeoff-a"]
        )
        current = viewer._capture_plan_update(
            "page-1", changed_takeoff_uids=["takeoff-c", "takeoff-a"]
        )
        merged = viewer._coalesce_remote_plan_updates(previous, current)
        self.assertEqual(
            merged.changed_takeoff_uids, ("takeoff-a", "takeoff-b", "takeoff-c")
        )
        viewer.cleanup()

    def test_stale_barrier_runtime_rejects_worker_result(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        completed = []
        self.assertTrue(
            self._request_takeoffs(
                viewer, completed, ["takeoff-1"], self._barrier(is_current=False)
            )
        )
        pool.finish()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [False])
        viewer.cleanup()

    def test_bid_switch_rejects_worker_result(self):
        viewer, state, bridge, pool, _threads = self._make_viewer()
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        pool.finish()
        state.bid_ref = BidRef("sql-db", "bid-2")
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [False])
        viewer.cleanup()

    def test_local_plan_update_confirms_in_flight_remote_result(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        pool.finish()
        viewer.update_plan_view("page-1")
        self.assertEqual(viewer.plan_view.refreshes, 1)
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        # 2026-12-17: the local refresh read project data after the change,
        # so it showed it; reporting False here started a reload.
        self.assertEqual(viewer.plan_view.refreshes, 1)
        self.assertEqual(completed, [True])
        viewer.cleanup()

    def test_clearing_the_plan_confirms_in_flight_remote_result_without_drawing(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        pool.finish()
        viewer.clear_plan_view()
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [True])
        viewer.cleanup()

    def test_clearing_without_a_plan_view_does_nothing(self):
        viewer, _state, _bridge, _pool, _threads = self._make_viewer()
        viewer.plan_view = None
        self.assertIsNone(viewer.clear_plan_view())
        viewer.cleanup()

    def test_page_deleted_during_preparation_rejects_worker_result(self):
        viewer, _state, bridge, pool, _threads = self._make_viewer()
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        pool.finish()
        viewer._project_data.get_page = lambda _page_uid: None
        callback, payload = bridge.callbacks.pop(0)
        callback(payload)
        self.assertEqual(viewer.plan_view.refreshes, 0)
        self.assertEqual(completed, [False])
        viewer.cleanup()

    def test_update_without_an_active_page_uses_the_first_of_several_selected_pages(
        self,
    ):
        viewer, state, _bridge, _pool, _threads = self._make_viewer()
        state.active_page_uid = None
        viewer._project_data.get_selected_page_uids = lambda: ["page-1", "page-2"]
        viewer.update_plan_view_for_active()
        self.assertEqual(viewer.plan_view.last_refresh_payload["page"].uid, "page-1")
        viewer.cleanup()

    def test_missing_bid_refreshes_the_plan_without_changing_snap_settings(self):
        viewer, _state, _bridge, _pool, _threads = self._make_viewer()
        viewer._project_data.get_bid = lambda _bid_ref: None
        applied = []
        viewer.plan_view.set_snap_settings = lambda *settings: applied.append(settings)
        viewer.update_plan_view("page-1")
        self.assertEqual(viewer.plan_view.refreshes, 1)
        self.assertEqual(applied, [])
        viewer.cleanup()

    def test_request_refusals_name_their_cause(self):
        cases = {
            "session": (
                lambda _viewer, _state: None,
                {"runtime_generation": 3},
                ProjectionFailureCause.SESSION_CHANGED,
            ),
            "navigation": (
                lambda _viewer, state: setattr(
                    state, "bid_ref", BidRef("sql-db", "bid-2")
                ),
                {},
                ProjectionFailureCause.NAVIGATION_CHANGED,
            ),
            "no page": (
                lambda _viewer, state: setattr(state, "active_page_uid", None),
                {},
                ProjectionFailureCause.PAGE_MISSING,
            ),
            "unknown page": (
                lambda _viewer, state: setattr(state, "active_page_uid", "missing"),
                {},
                ProjectionFailureCause.PAGE_MISSING,
            ),
            "closed": (
                lambda viewer, _state: setattr(viewer, "plan_view", None),
                {},
                ProjectionFailureCause.SURFACE_CLOSED,
            ),
        }
        for label, (change, barrier_values, cause) in cases.items():
            with self.subTest(refusal=label):
                viewer, state, _bridge, _pool, _threads = self._make_viewer()
                change(viewer, state)
                barrier = self._barrier(**barrier_values)
                self.assertFalse(self._request_takeoffs(viewer, [], ["t"], barrier))
                self.assertEqual(barrier.failure_cause, cause)
                viewer.cleanup()

    def test_request_rejects_runtime_generation_mismatch(self):
        viewer, _state, _bridge, pool, _threads = self._make_viewer()
        completed = []
        self.assertFalse(
            self._request_takeoffs(
                viewer, completed, ["takeoff-1"], self._barrier(runtime_generation=3)
            )
        )
        self.assertEqual(pool.threads, [])
        self.assertEqual(completed, [])
        viewer.cleanup()

    def test_request_rejects_when_selected_bid_differs(self):
        viewer, state, _bridge, pool, _threads = self._make_viewer()
        state.bid_ref = BidRef("sql-db", "bid-2")
        completed = []
        self.assertFalse(self._request_takeoffs(viewer, completed, ["takeoff-1"]))
        self.assertEqual(pool.threads, [])
        self.assertEqual(completed, [])
        viewer.cleanup()

    def test_request_rejects_without_active_page_or_unknown_page(self):
        viewer, state, _bridge, pool, _threads = self._make_viewer()
        completed = []
        state.active_page_uid = None
        self.assertFalse(self._request_takeoffs(viewer, completed, ["takeoff-1"]))
        state.active_page_uid = "missing-page"
        self.assertFalse(self._request_takeoffs(viewer, completed, ["takeoff-1"]))
        self.assertEqual(pool.threads, [])
        self.assertEqual(completed, [])
        viewer.cleanup()

    def test_request_rejects_without_plan_view(self):
        viewer, _state, _bridge, pool, _threads = self._make_viewer()
        viewer.plan_view = None
        completed = []
        self.assertFalse(self._request_takeoffs(viewer, completed, ["takeoff-1"]))
        self.assertEqual(pool.threads, [])
        self.assertEqual(completed, [])
        viewer.cleanup()

    def test_cleanup_rejects_in_flight_remote_update_and_blocks_projection(self):
        pool = _ManualThreadPool()
        viewer, _state, bridge, _pool, _threads = self._make_viewer(pool)
        plan_view = viewer.plan_view
        completed = []
        self._request_takeoffs(viewer, completed, ["takeoff-1"])
        viewer.cleanup()
        self.assertEqual(completed, [False])
        pool.run_next()
        for callback, payload in bridge.callbacks:
            callback(payload)
        self.assertEqual(plan_view.refreshes, 0)
        self.assertEqual(completed, [False])


class ViewerSyncCoordinatorOverlayRefreshTests(unittest.TestCase):
    def _make_coordinator(self, plan_view):
        coordinator = ViewerSyncCoordinator(
            ui_state_manager=FakeUiState(),
            ui_access_manager=None,
            color_service=FakeColorService(),
            project_data=FakeProjectData(),
            callback_bridge=SimpleNamespace(
                dispatch=lambda callback, payload: callback(payload)
            ),
        )
        coordinator.plan_view = plan_view
        return coordinator

    def test_same_loaded_page_uses_overlay_refresh_without_load_page(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator.update_plan_view("page-1")
        self.assertEqual(plan_view.overlay_calls, 1)
        self.assertEqual(plan_view.load_calls, 0)
        self.assertEqual(plan_view.prefetch_calls, [])
        self.assertEqual(
            plan_view.overlay_options[0]["hidden_layer_uids"], {"annotation-layer"}
        )
        self.assertEqual(plan_view.snap_settings, [(2.0, 0)])

    def test_local_plan_update_snapshots_mutable_condition_display_size(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        condition = Condition(
            uid="count-1",
            condition_type=Condition.TYPE_COUNT,
            display_size=100.0,
        )
        coordinator._project_data.get_bid_conditions = lambda: {
            condition.uid: condition
        }
        coordinator.update_plan_view("page-1")
        rendered_condition = plan_view.overlay_options[0]["conditions"][condition.uid]
        condition.display_size = 175.0
        self.assertIsNot(rendered_condition, condition)
        self.assertEqual(rendered_condition.display_size, 100.0)
        coordinator.update_plan_view("page-1")
        self.assertEqual(
            plan_view.overlay_options[1]["conditions"][condition.uid].display_size,
            175.0,
        )

    def test_plan_refresh_keeps_all_placement_conditions_in_transparent_color_map(
        self,
    ):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        conditions = {
            uid: Condition(
                uid=uid,
                condition_type=Condition.TYPE_LINEAR,
                color_fill=0x336699,
            )
            for uid in ("primary", "secondary")
        }
        coordinator._project_data.get_bid_conditions = lambda: conditions
        coordinator._ui_state.place_condition_uids = ["primary", "secondary"]
        coordinator._ui_state.state = SimpleNamespace(
            display_mode_2d=Config.DISPLAY_MODE_TRANSPARENT,
            grayscale_enabled=False,
        )
        coordinator._color_service = ColorService()
        coordinator.update_plan_view("page-1")
        color_map = plan_view.overlay_options[0]["color_map"]
        self.assertEqual(set(color_map), {"primary", "secondary"})
        self.assertEqual(color_map["primary"].opacity, 0.5)
        self.assertEqual(color_map["secondary"].opacity, 0.5)
        self.assertEqual(color_map["primary"].hex, "#996633")
        self.assertEqual(color_map["secondary"].hex, "#996633")

    def test_same_loaded_page_passes_annotation_change_metadata(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator.update_plan_view(
            "page-1",
            changed_annotation_uids=["ann-1"],
            changed_annotation_types=[ANNOTATION_TYPE_TEXT],
        )
        self.assertEqual(plan_view.overlay_calls, 1)
        self.assertEqual(plan_view.load_calls, 0)
        self.assertEqual(
            plan_view.overlay_options[0]["changed_annotation_uids"], ["ann-1"]
        )
        self.assertEqual(
            plan_view.overlay_options[0]["changed_annotation_types"],
            [ANNOTATION_TYPE_TEXT],
        )

    def test_different_current_page_uses_full_load_page(self):
        plan_view = FakePlanView(current_page_uid="page-2", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator.update_plan_view("page-1")
        self.assertEqual(plan_view.overlay_calls, 0)
        self.assertEqual(plan_view.load_calls, 1)
        self.assertEqual(len(plan_view.prefetch_calls), 1)
        self.assertEqual(plan_view.prefetch_calls[0][0].uid, "page-1")
        self.assertEqual(plan_view.load_options[0]["page"].uid, "page-1")
        self.assertEqual(
            plan_view.load_options[0]["hidden_layer_uids"], {"annotation-layer"}
        )
        self.assertEqual(plan_view.snap_settings, [(2.0, 0)])

    def test_hidden_loaded_annotation_is_retained_for_later_layer_reveal(self):
        plan_view = FakePlanView(current_page_uid="page-2", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        annotation = BidAnnotation(
            uid="ann-hidden",
            annotation_type=ANNOTATION_TYPE_TEXT,
            page_uid="page-1",
            layer_uid="annotation-layer",
            position=[20.0, 20.0, 80.0, 24.0],
            properties={"Text": "Hidden note"},
            visible=False,
        )
        coordinator._project_data.get_page_annotations = lambda _page_uid: [annotation]
        coordinator.update_plan_view("page-1")
        self.assertEqual(
            [item.uid for item in plan_view.load_options[0]["annotations"]],
            ["ann-hidden"],
        )
        self.assertEqual(
            plan_view.load_options[0]["hidden_layer_uids"], {"annotation-layer"}
        )

    def test_annotation_change_on_different_current_page_uses_full_load_page(self):
        plan_view = FakePlanView(current_page_uid="page-2", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator.update_plan_view(
            "page-1",
            changed_annotation_uids=["ann-1"],
            changed_annotation_types=[ANNOTATION_TYPE_TEXT],
        )
        self.assertEqual(plan_view.overlay_calls, 0)
        self.assertEqual(plan_view.load_calls, 1)

    def test_same_page_render_identity_mismatch_falls_back_to_load_page(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=False)
        coordinator = self._make_coordinator(plan_view)
        coordinator.update_plan_view("page-1")
        self.assertEqual(plan_view.overlay_calls, 1)
        self.assertEqual(plan_view.load_calls, 1)
        self.assertEqual(len(plan_view.prefetch_calls), 1)
        self.assertEqual(plan_view.prefetch_calls[0][0].uid, "page-1")
        self.assertEqual(
            plan_view.overlay_options[0]["hidden_layer_uids"], {"annotation-layer"}
        )
        self.assertEqual(
            plan_view.load_options[0]["hidden_layer_uids"], {"annotation-layer"}
        )
        self.assertEqual(plan_view.snap_settings, [(2.0, 0)])

    def test_missing_page_uses_one_canonical_clear_transition(self):
        plan_view = FakePlanView(current_page_uid="page-1")
        coordinator = self._make_coordinator(plan_view)
        initial_generation = coordinator._remote_update_generation
        coordinator.update_plan_view("missing-page")
        self.assertEqual(plan_view.clear_calls, 1)
        self.assertEqual(
            coordinator._remote_update_generation,
            initial_generation + 1,
        )
        self.assertEqual(plan_view.overlay_calls, 0)
        self.assertEqual(plan_view.load_calls, 0)

    def test_force_overlay_refresh_is_forwarded_only_when_requested(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator.update_plan_view("page-1")
        coordinator.update_plan_view("page-1", force_overlay_refresh=True)
        self.assertEqual(
            [options["force_overlay_refresh"] for options in plan_view.overlay_options],
            [False, True],
        )

    def test_update_for_active_page_falls_back_to_first_selected_page(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator._ui_state = SimpleNamespace(
            active_page_uid=None,
            place_condition_uids=[],
            state=SimpleNamespace(display_mode_2d="condition", grayscale_enabled=False),
            get_selected_bid_ref=lambda: BidRef("bid.mdb", "bid-1"),
        )
        coordinator._project_data.get_selected_page_uids = lambda: ["page-1"]
        coordinator.update_plan_view_for_active(changed_takeoff_uids=["takeoff-1"])
        self.assertEqual(plan_view.overlay_calls, 1)
        self.assertEqual(
            plan_view.overlay_options[0]["changed_takeoff_uids"], ["takeoff-1"]
        )
        self.assertEqual(plan_view.overlay_options[0]["page"].uid, "page-1")

    def test_update_for_active_page_clears_without_active_or_selected_page(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        coordinator._ui_state = SimpleNamespace(active_page_uid=None)
        coordinator._project_data.get_selected_page_uids = list
        coordinator.update_plan_view_for_active()
        self.assertEqual(plan_view.clear_calls, 1)
        self.assertEqual(plan_view.overlay_calls, 0)
        self.assertEqual(plan_view.load_calls, 0)

    def test_license_plan_state_renders_when_allowed_and_clears_when_denied(self):
        plan_view = FakePlanView(current_page_uid="page-1", overlay_result=True)
        coordinator = self._make_coordinator(plan_view)
        allowed = []
        coordinator._access = SimpleNamespace(
            is_allowed=lambda feature: allowed.append(feature) or len(allowed) == 1
        )
        coordinator.update_license_plan_state()
        self.assertEqual(plan_view.overlay_calls, 1)
        self.assertEqual(plan_view.clear_calls, 0)
        coordinator.update_license_plan_state()
        self.assertEqual(plan_view.overlay_calls, 1)
        self.assertEqual(plan_view.clear_calls, 1)
        self.assertEqual(allowed, [Feature.VIEW_2D, Feature.VIEW_2D])


class PageAreaProjectionTests(unittest.TestCase):
    def test_viewer_projects_page_area_without_recapturing_page_graph(self):
        selections = {"42": "area-2"}
        calls = []
        viewer = ViewerSyncCoordinator.__new__(ViewerSyncCoordinator)
        viewer._project_data = SimpleNamespace(
            get_page_area_selections=lambda: selections
        )
        viewer.plan_view = SimpleNamespace(
            current_page_uid="42",
            refresh_page_area_selection=lambda value: calls.append(value) or True,
        )
        self.assertTrue(viewer.update_page_area_selection("42"))
        self.assertEqual(calls, [selections])

    def test_page_area_projection_skips_other_page_and_missing_plan_view(self):
        calls = []
        viewer = ViewerSyncCoordinator.__new__(ViewerSyncCoordinator)
        viewer._project_data = SimpleNamespace(get_page_area_selections=dict)
        viewer.plan_view = SimpleNamespace(
            current_page_uid="42",
            refresh_page_area_selection=lambda value: calls.append(value) or True,
        )
        self.assertFalse(viewer.update_page_area_selection("43"))
        self.assertEqual(calls, [])
        viewer.plan_view = None
        self.assertFalse(viewer.update_page_area_selection("42"))

    def test_page_area_projection_reports_plan_view_refusal(self):
        viewer = ViewerSyncCoordinator.__new__(ViewerSyncCoordinator)
        viewer._project_data = SimpleNamespace(get_page_area_selections=dict)
        viewer.plan_view = SimpleNamespace(
            current_page_uid="42",
            refresh_page_area_selection=lambda _value: False,
        )
        self.assertFalse(viewer.update_page_area_selection("42"))
