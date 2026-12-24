import contextlib
from enum import Enum, auto

from ..managers.ui_access_manager import MAIN_PLAN_SURFACE_ID, Feature
from .navigation_state_machine import NavState


class PlacementState(Enum):
    IDLE = auto()
    READY = auto()
    AREA_IN_PROGRESS = auto()


class PlacementCoordinator:
    def __init__(
        self, ui_state_manager, ui_access_manager, color_service, project_data
    ):
        self._ui_state = ui_state_manager
        self._access = ui_access_manager
        self._color_service = color_service
        self._project_data = project_data
        self._plan_view = None
        self._state = PlacementState.IDLE
        self._nav = None
        self._area_placement_in_progress = False
        self._condition_type: int | None = None
        self._condition_identities: tuple[tuple[str, object], ...] = ()

    def set_nav(self, nav) -> None:
        self._nav = nav

    @property
    def state(self) -> PlacementState:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._state != PlacementState.IDLE

    @property
    def condition_uid(self) -> str | None:
        return self._ui_state.place_condition_uid

    def uses_any_condition(self, condition_uids: list[str]) -> bool:
        return self.is_active and not set(condition_uids).isdisjoint(
            self._ui_state.place_condition_uids
        )

    def set_plan_view(self, view) -> None:
        prev = self._plan_view
        if prev:
            self._disconnect_plan_view(prev)
        self._plan_view = view
        if view:
            view.place_exited.connect(self._on_place_exited)
            view.area_placement_in_progress.connect(self._on_area_placement_changed)

    def enter(self, condition_uid: str, condition_uids: list) -> bool:
        if not self._plan_view:
            return False
        if not self._access.is_allowed(Feature.PLACE_PLAN_ITEMS):
            return False
        if not self._has_active_page_context():
            self.force_exit()
            return False
        if not self._is_condition_placeable(condition_uid):
            self.force_exit()
            return False
        condition_uids = self._normalize_place_condition_uids(
            condition_uid, condition_uids
        )
        self._ui_state.set_place_condition_uids(condition_uids)
        self._ensure_color_map_includes(condition_uids)
        activated = self._plan_view.activate_place_for_condition(
            condition_uid, condition_uids
        )
        if not activated:
            self.force_exit()
            self._ui_state.clear_place_condition()
            return False
        self._ui_state.place_condition_uid = condition_uid
        conditions = self._project_data.get_bid_conditions()
        condition = conditions.get(condition_uid)
        self._condition_type = condition.condition_type if condition else None
        self._condition_identities = tuple(
            (uid, conditions[uid]) for uid in condition_uids
        )
        self._state = PlacementState.READY
        if self._nav:
            self._nav.transition_to(NavState.PLACE_MODE)
        return True

    def exit(self) -> None:
        if self._state == PlacementState.IDLE:
            return
        if self._plan_view:
            self._plan_view.cancel_place_mode()
        self._finalize_exit()

    def force_exit(self) -> None:
        if self._plan_view:
            self._plan_view.cancel_place_mode()
        self._finalize_exit()

    def _on_place_exited(self) -> None:
        self._finalize_exit()

    def _on_area_placement_changed(self, in_progress: bool) -> None:
        in_progress = bool(in_progress)
        if self._area_placement_in_progress == in_progress:
            return
        self._area_placement_in_progress = in_progress
        if in_progress and self._state == PlacementState.READY:
            self._state = PlacementState.AREA_IN_PROGRESS
        elif not in_progress and self._state == PlacementState.AREA_IN_PROGRESS:
            self._state = PlacementState.READY
        self._access.set_area_placement_active(
            in_progress, surface_id=MAIN_PLAN_SURFACE_ID
        )

    def _finalize_exit(self) -> None:
        self._condition_identities = ()
        if self._state == PlacementState.IDLE:
            return
        self._state = PlacementState.IDLE
        self._condition_type = None
        self._ui_state.clear_place_condition()
        if self._area_placement_in_progress:
            self._on_area_placement_changed(False)
        if self._nav and self._nav.current_state == NavState.PLACE_MODE:
            self._nav.transition_to(NavState.BID_ACTIVE_PAGES_SELECTED)

    def _is_condition_placeable(self, condition_uid: str) -> bool:
        condition = self._project_data.get_bid_conditions().get(condition_uid)
        return bool(condition and condition.layer_visible)

    def _has_active_page_context(self) -> bool:
        if not self._ui_state.active_page_uid:
            return False
        return not (
            self._nav
            and self._nav.current_state
            not in (NavState.BID_ACTIVE_PAGES_SELECTED, NavState.PLACE_MODE)
        )

    def _normalize_place_condition_uids(
        self, active_uid: str, condition_uids: list
    ) -> list:
        conditions = self._project_data.get_bid_conditions()
        active = conditions.get(active_uid)
        active_type = active.condition_type if active is not None else None
        ordered = []
        seen = set()
        for uid in [*list(condition_uids or []), active_uid]:
            condition = conditions.get(uid) if uid else None
            if (
                not uid
                or uid in seen
                or condition is None
                or not condition.layer_visible
                or condition.condition_type != active_type
            ):
                continue
            ordered.append(uid)
            seen.add(uid)
        return ordered

    def reconcile_authoritative_conditions(
        self, *, accept_reconstructed_conditions: bool = False
    ) -> bool:
        if self._state == PlacementState.IDLE:
            return True
        conditions = self._project_data.get_bid_conditions()
        active_uid = self._ui_state.place_condition_uid
        active = conditions.get(active_uid) if active_uid else None
        current_uids = tuple(self._ui_state.place_condition_uids)
        expected_uids = tuple(uid for uid, _condition in self._condition_identities)
        if (
            active is None
            or not active.layer_visible
            or active.condition_type != self._condition_type
            or current_uids != expected_uids
        ):
            self.force_exit()
            return False
        for uid in self._ui_state.place_condition_uids:
            condition = conditions.get(uid)
            if (
                condition is None
                or not condition.layer_visible
                or condition.condition_type != self._condition_type
            ):
                self.force_exit()
                return False
        identities_changed = any(
            conditions.get(uid) is not condition
            for uid, condition in self._condition_identities
        )
        if identities_changed:
            if not accept_reconstructed_conditions:
                self.force_exit()
                return False
            self._condition_identities = tuple(
                (uid, conditions[uid]) for uid in current_uids
            )
        return True

    def _ensure_color_map_includes(self, condition_uids: list) -> None:
        conditions = self._project_data.get_bid_conditions()
        extra_condition_uids = set(condition_uids)
        page_takeoffs = self._project_data.get_page_takeoffs(
            self._ui_state.active_page_uid
        )
        display_mode = self._ui_state.state.display_mode_2d
        grayscale_enabled = self._ui_state.state.grayscale_enabled
        _, color_map = self._color_service.get_color_mapping(
            conditions,
            page_takeoffs,
            display_mode,
            grayscale_enabled,
            extra_condition_uids=extra_condition_uids,
        )
        self._plan_view.update_color_map(color_map)

    def _disconnect_plan_view(self, view) -> None:
        connections = (
            (view.place_exited, self._on_place_exited),
            (view.area_placement_in_progress, self._on_area_placement_changed),
        )
        for signal, callback in connections:
            with contextlib.suppress(RuntimeError):
                signal.disconnect(callback)

    def cleanup(self) -> None:
        if self._plan_view:
            self._disconnect_plan_view(self._plan_view)
        self._plan_view = None
        self._nav = None
        self._ui_state = None
        self._access = None
        self._color_service = None
        self._project_data = None
