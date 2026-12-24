"""A main plan for a two-session model client: the real ViewerSyncCoordinator
and its projection pipeline over a fake plan that shows the client's local
rows. Preparations run inline; their results cross the client's UI-thread
queue, so they land on a later pump as in the app. Held projections retry
once per model round. A detached window can join it: the real
DetachedPageViewManager over the same kind of fake plan, counting its
unfinished annotation saves with the window's PlanEditSaves."""

from dataclasses import dataclass, replace
from types import SimpleNamespace

from ost_visualizer.application.dtos.collaboration_dtos import MutationOutcomeStatus
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.coordinators.viewer_sync_coordinator import (
    ViewerSyncCoordinator,
)
from ost_visualizer.presentation.managers.detached_page_view_manager import (
    DetachedPageViewManager,
)
from ost_visualizer.presentation.utils.plan_edit_saves import PlanEditSaves
from tests.helpers.sql.two_session_model import BID, TERMINAL_STATUSES

PLAN_PAGE = "plan-page"
OTHER_PAGE = "other-page"
_HIDDEN_FIELDS = frozenset({"version", "_bid"})


def _plan_apply_failed() -> RuntimeError:
    return RuntimeError("model plan apply failed")


@dataclass(frozen=True)
class PlanItem:
    kind: str
    uid: str
    fields: tuple

    @property
    def annotation_type(self) -> str:
        return self.uid.split("/", 1)[0]

    def with_fields(self, changes: dict) -> "PlanItem":
        merged = dict(self.fields)
        merged.update(changes)
        return replace(self, fields=tuple(sorted(merged.items())))


def plan_item(kind: str, uid: str, row: dict) -> PlanItem:
    return PlanItem(
        kind,
        uid,
        tuple(
            sorted(
                (key, value) for key, value in row.items() if key not in _HIDDEN_FIELDS
            )
        ),
    )


def _keyed(items) -> dict:
    return {(item.kind, item.uid): item for item in items}


class ModelPlan:
    """What TakeoffPlanView offers the viewer, over plain rows."""

    def __init__(self) -> None:
        self.current_page_uid = None
        self.shown: dict[tuple[str, str], PlanItem] = {}
        self.stored: dict[tuple[str, str], PlanItem] = {}
        self.editing = False
        self.pending: set[tuple[str, str]] = set()
        self.applies = 0
        self.newest_local_moves = dict
        self.keep_newer_local_edits = True
        self.regressions: list[str] = []

    def _show(self, page, shown: dict, stored: dict) -> None:
        self.current_page_uid = page.uid
        self.shown = shown
        self.stored = stored
        self.applies += 1

    def _with_local_edits(self, options: dict) -> tuple[dict, dict]:
        """What the plan shows for the incoming rows, and the incoming rows of
        the items whose unanswered local edit stays shown."""
        incoming = _keyed([*options["takeoffs"], *(options.get("annotations") or ())])
        newest = self.newest_local_moves() if self.keep_newer_local_edits else {}
        stored = {
            key: item
            for key, item in incoming.items()
            if key in newest and key in self.shown
        }
        return {**incoming, **{key: self.shown[key] for key in stored}}, stored

    def show_answered(self, key: tuple[str, str], refused: PlanItem | None) -> None:
        """The last save of the item was answered: the plan shows what it read
        meanwhile, else what the refused edit started from."""
        stored = self.stored.pop(key, None)
        if key in self.shown and (stored or refused):
            self.shown[key] = stored or refused

    def refresh_current_page_overlays(self, **options):
        if self.current_page_uid != options["page"].uid:
            return False
        before = dict(self.shown)
        self._show(options["page"], *self._with_local_edits(options))
        for key, newest in self.newest_local_moves().items():
            if before.get(key) == newest and self.shown.get(key) != newest:
                self.regressions.append(
                    f"{key[1]} showed {dict(self.shown[key].fields)} over the newer "
                    f"local move {dict(newest.fields)}"
                )
        return True

    def load_page(self, **options) -> None:
        if self.current_page_uid == options["page"].uid:
            self.refresh_current_page_overlays(**options)
            return
        incoming = [*options["takeoffs"], *(options.get("annotations") or ())]
        self._show(options["page"], _keyed(incoming), {})

    def clear(self) -> None:
        self.current_page_uid = None
        self.shown = {}
        self.stored = {}

    def set_snap_settings(self, *_settings) -> None:
        return None

    def prefetch_nearby_pages(self, *_args) -> None:
        return None

    def has_active_remote_projection_blocker(self) -> bool:
        return self.editing

    def shows_overlay_state(self, page, takeoffs, _conditions, _colors, **options):
        shown, stored = self._with_local_edits({**options, "takeoffs": takeoffs})
        if self.current_page_uid != page.uid or self.shown != shown:
            return False
        self.stored = stored
        return True

    def overlay_state_marker(self) -> object:
        return (self.current_page_uid, dict(self.shown))

    def has_pending_mutations(self) -> bool:
        return bool(self.pending)


class _PlanData:
    def __init__(self, client) -> None:
        self._client = client
        self.pages = {
            PLAN_PAGE: Page(uid=PLAN_PAGE, name="Plan"),
            OTHER_PAGE: Page(uid=OTHER_PAGE, name="Other"),
        }

    def _items(self, kind: str) -> list[PlanItem]:
        return [
            plan_item(kind, uid, row)
            for (row_kind, uid), row in sorted(
                self._client.reconciliation.local.items()
            )
            if row_kind == kind
        ]

    def get_page(self, page_uid):
        return self.pages.get(page_uid)

    def get_all_pages(self):
        return list(self.pages.values())

    def get_selected_page_uids(self):
        return [PLAN_PAGE]

    def get_bid_conditions(self):
        return {}

    def get_page_takeoffs(self, page_uid):
        return self._items("takeoff") if page_uid == PLAN_PAGE else []

    def get_page_annotations(self, page_uid):
        return self._items("annotation") if page_uid == PLAN_PAGE else []

    def get_page_area_selections(self):
        return {}

    def get_hidden_layer_uids(self):
        return set()

    def get_bid(self, _bid_ref):
        return None

    def get_current_bid_ref(self):
        return BidRef(self._client.database_id, str(BID))

    def get_annotation_layer_uid(self):
        return None

    def get_all_takeoffs(self):
        return []


class _Colors:
    def get_color_mapping(self, *_args):
        return {}, {}


class _InlinePool:
    def start(self, runnable) -> None:
        runnable.run()


class ModelPlanSurface:
    def __init__(self, client, *, retry_limit: int = 1000) -> None:
        self.client = client
        self.plan = ModelPlan()
        self.state = SimpleNamespace(
            active_page_uid=PLAN_PAGE,
            place_condition_uids=[],
            state=SimpleNamespace(display_mode_2d="condition", grayscale_enabled=False),
            get_selected_bid_ref=lambda: BidRef(client.database_id, str(BID)),
        )
        self.retries = []
        self.viewer = ViewerSyncCoordinator(
            self.state,
            None,
            _Colors(),
            _PlanData(client),
            client.dispatcher,
            plan_update_thread_pool=_InlinePool(),
            projection_retry_scheduler=lambda _delay, retry: self.retries.append(retry),
            projection_retry_limit=retry_limit,
        )
        self.viewer.plan_view = self.plan
        self.viewer.update_plan_view(PLAN_PAGE)
        self.fail_next_projection = False
        pipeline = self.viewer._remote_pipeline
        pipeline._apply = self._failing(pipeline._apply)
        pipeline._hooks = replace(
            pipeline._hooks, apply_latest=self._failing(pipeline._hooks.apply_latest)
        )
        self.previews: list[tuple] = []
        self.local: dict[tuple[str, str], PlanItem] = {}
        self.plan.newest_local_moves = self._newest_local_moves
        self.listeners: list = []
        client.reconciliation.surface = self
        client.round_hooks.append(self.tick)

    def _failing(self, apply):
        def apply_or_fail(value):
            if self.fail_next_projection:
                self.fail_next_projection = False
                raise _plan_apply_failed()
            return apply(value)

        return apply_or_fail

    def project(self, hydrated, barrier, kind: str) -> None:
        if kind == "full" or barrier is None:
            # A reload delivers the results it cancels before its own load.
            self.settle_previews()
            self.viewer.update_plan_view(self.state.active_page_uid)
            for listener in self.listeners:
                listener.refresh()
            return
        changes = hydrated.batch.changes
        families = {
            "takeoffs": tuple(
                change.resource.resource_id
                for change in changes
                if change.resource.resource_type == "takeoff"
            ),
            "annotations": tuple(
                change.resource.resource_id
                for change in changes
                if change.resource.resource_type == "annotation"
            ),
        }
        families = {family: uids for family, uids in families.items() if uids}
        if not families:
            return
        token = barrier.register("main-plan")
        accepted = self.viewer.request_remote_plan_update(
            database_id=barrier.database_id,
            runtime_generation=barrier.runtime_generation,
            bid_uid=str(BID),
            resource_uids_by_family=families,
            barrier=barrier,
            completion=token.complete,
        )
        if not accepted:
            token.complete(False)
        for listener in self.listeners:
            listener.project(barrier, families)

    def preview(self, key: tuple[str, str], fields: dict, operation) -> None:
        """The plan moves the item before the save, marks it pending, and puts
        it back if the save does not commit."""
        shown = self.plan.shown.get(key)
        if shown is None:
            return
        self.plan.shown[key] = self.local[key] = shown.with_fields(fields)
        self.plan.pending.add(key)
        self.previews.append((operation, key, shown))

    def _newest_local_moves(self) -> dict:
        """Items with a local move that waits for its answer, as
        PlanViewActionHandler reports them with set_newer_local_edit_uids."""
        return {
            key: self.local[key]
            for _operation, key, _before in self.previews
            if key in self.local
        }

    def tick(self) -> None:
        pending, self.retries[:] = list(self.retries), []
        for retry in pending:
            retry()
        self.settle_previews()

    def settle_previews(self) -> None:
        for entry in list(self.previews):
            operation, key, before = entry
            if (
                not operation.results
                or operation.results[-1].outcome_status not in TERMINAL_STATUSES
            ):
                continue
            self.previews.remove(entry)
            refused = (
                operation.results[-1].outcome_status != MutationOutcomeStatus.COMMITTED
            )
            if not any(other_key == key for _op, other_key, _b in self.previews):
                self.plan.pending.discard(key)
                self.plan.show_answered(key, before if refused else None)

    def switch_page(self, page_uid: str) -> None:
        self.state.active_page_uid = page_uid
        self.viewer.update_plan_view(page_uid)

    def held(self) -> bool:
        pipeline = self.viewer._remote_pipeline
        return pipeline is not None and pipeline._held is not None

    def expected(self) -> dict:
        data = _PlanData(self.client)
        return _keyed(
            [
                *data.get_page_takeoffs(self.state.active_page_uid),
                *data.get_page_annotations(self.state.active_page_uid),
            ]
        )

    def close(self) -> None:
        if self.viewer._remote_pipeline is not None:
            self.viewer.cleanup()


class _DetachedWindow:
    """What AnnotationViewWindow offers its manager; close() is what its
    closeEvent does before Qt deletes it (cleanup drops the plan view)."""

    def __init__(self, plan: ModelPlan) -> None:
        self.plan_view = plan
        self._is_closing = False

    def update_navigation(self, *_args, **_options) -> None:
        return None

    def set_access_state(self, _state) -> None:
        return None

    def update_page(self, page_data) -> None:
        if self._is_closing:
            return
        self.plan_view.load_page(
            page=page_data.page,
            takeoffs=page_data.takeoffs,
            annotations=page_data.annotations,
        )

    def close(self) -> None:
        self._is_closing = True
        self.plan_view = None


class ModelDetachedSurface:
    """A detached window on the plan page: the real DetachedPageViewManager on
    the client's event bus and UI-thread queue, its plan a ModelPlan. The
    window marks its annotations pending and reports newer local edits from
    PlanEditSaves, as AnnotationViewWindow does."""

    def __init__(self, client, main: ModelPlanSurface, *, retry_limit: int = 1000):
        self.client = client
        self.plan = ModelPlan()
        self.window = _DetachedWindow(self.plan)
        self.closed = False
        self.view = SimpleNamespace(
            uid="detached",
            bid_ref=BidRef(client.database_id, str(BID)),
            target_page_uid=PLAN_PAGE,
            target_named_view_uid="",
        )
        self.manager = DetachedPageViewManager(
            client.events,
            None,
            SimpleNamespace(get_active_view=lambda: self.view),
            _PlanData(client),
            Config(),
            None,
            _Colors(),
            SimpleNamespace(get_thread_callback_bridge=lambda: client.dispatcher),
            SimpleNamespace(
                get_plan_surface_access=lambda _context: None,
                clear_plan_surface_interaction=lambda _surface_id: None,
            ),
            window_factory=None,
        )
        self.retries = []
        pipeline = self.manager._remote_plan_pipeline
        pipeline._thread_pool = _InlinePool()
        pipeline._retry_scheduler = lambda _delay, retry: self.retries.append(retry)
        pipeline._retry_limit = retry_limit
        self.manager._window = self.window
        self.context = (client.database_id, str(BID))
        self.saves = PlanEditSaves()
        self.previews: list[tuple] = []
        self.local: dict[tuple[str, str], PlanItem] = {}
        self.plan.newest_local_moves = self._newest_local_moves
        self.manager.refresh_active_view()
        main.listeners.append(self)
        client.round_hooks.append(self.tick)

    def project(self, barrier, families: dict) -> None:
        """What the reconciliation service publishes for the batch."""
        self.client.events.publish(
            AppEvents.REMOTE_PLAN_PROJECTION_REQUESTED,
            database_id=barrier.database_id,
            bid_uid=str(BID),
            runtime_generation=barrier.runtime_generation,
            families=tuple(sorted(families)),
            condition_changed_fields=None,
            condition_change_operations=(),
            areas_changed=False,
            barrier=barrier,
            affected_page_uids_by_family=dict.fromkeys(families, (PLAN_PAGE,)),
        )

    def refresh(self) -> None:
        self.settle_previews()
        self.manager.refresh_active_view()

    def preview(self, key: tuple[str, str], fields: dict, operation) -> None:
        shown = self.plan.shown.get(key)
        if self.closed or shown is None:
            return
        self.plan.shown[key] = self.local[key] = shown.with_fields(fields)
        save = self.saves.begin(self.context, (key,))
        self.plan.pending = self.saves.pending(self.context)
        self.previews.append((operation, key, (shown, self.local[key]), save))

    def _newest_local_moves(self) -> dict:
        return {
            key: self.local[key]
            for key in self.saves.pending(self.context)
            if key in self.local
        }

    def tick(self) -> None:
        pending, self.retries[:] = list(self.retries), []
        for retry in pending:
            retry()
        self.settle_previews()

    def settle_previews(self) -> None:
        for entry in list(self.previews):
            operation, key, move, save = entry
            if (
                not operation.results
                or operation.results[-1].outcome_status not in TERMINAL_STATUSES
            ):
                continue
            self.previews.remove(entry)
            committed = (
                operation.results[-1].outcome_status == MutationOutcomeStatus.COMMITTED
            )
            due = self.saves.finish(self.context, save, committed, {key: move})
            self.plan.pending = self.saves.pending(self.context)
            if key not in self.plan.pending:
                target, _shown = due.get(key, (None, None))
                self.plan.show_answered(key, target)

    def close_window(self) -> None:
        self.closed = True
        self.window.close()

    def held(self) -> bool:
        pipeline = self.manager._remote_plan_pipeline
        return pipeline is not None and pipeline._held is not None

    def expected(self) -> dict:
        data = _PlanData(self.client)
        return _keyed(
            [
                *data.get_page_takeoffs(PLAN_PAGE),
                *data.get_page_annotations(PLAN_PAGE),
            ]
        )

    def close(self) -> None:
        self.manager.shutdown()
