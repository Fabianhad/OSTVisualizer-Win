"""A main window reduced to what decides the 3D frame: the real coordinator
methods, the real 3D viewer and real tab and view widgets. The renderer only
remembers whether its last frame was the scene or the bare background, and the
mesh worker delivers when the test says so."""

from types import SimpleNamespace

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.mesh_geometry_dto import MeshSceneIdentity
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.config import TAB_INDEX_TAKEOFF
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from tests.presentation.components.mesh_support import (
    FakeMeshRenderer,
    FakeMeshScene,
)
from tests.presentation.coordinators.ui_event_coordinator_support import (
    FakeMeshAccess,
    FakeMeshPlanSignaler,
    mesh_geometry,
)

PROJECTS = 0
SUMMARY = 2
VIEW_3D = 0
VIEW_2D = 1
BACKGROUND = "background"
PAGES = ("page-1", "page-2", "page-3")
IDENTITY_MATRIX = [float(row == column) for row in range(4) for column in range(4)]


class ColorService:
    def convert_to_rgba(self, _color):
        return 1.0, 0.0, 0.0, 1.0


class FrameRenderer(FakeMeshRenderer):
    def __init__(self):
        super().__init__(FakeMeshScene([]))
        self.suspended = True
        self.frame = BACKGROUND
        self.frames = 0
        self.view_projection = list(IDENTITY_MATRIX)

    def set_background_color(self, *_color):
        pass

    def _draw(self):
        self.frames += 1
        self.frame = (
            BACKGROUND
            if self.suspended or self.scene.empty()
            else tuple(self.scene.takeoff_uids)
        )

    def render(self):
        self._draw()

    def clear_frame(self):
        super().clear_frame()
        self.frame = BACKGROUND

    def suspend(self):
        super().suspend()
        self.suspended = True
        self.frame = BACKGROUND

    def resume(self):
        super().resume()
        self.suspended = False

    def shutdown(self):
        pass

    def plan_view_state(self):
        return {
            "view_projection": list(self.view_projection),
            "eye": (0.0, 0.0, 1.0),
            "focal_px": 1.0,
            "viewport": self.resize_calls[-1] if self.resize_calls else (0, 0),
        }


class MeshWorker:
    """VisualizationService without its thread: one result per newest request."""

    def __init__(self, stage):
        self.stage = stage
        self.generation = 0
        self.pending = None
        self.requests = 0
        self.failed = False

    def refresh_mesh_view(self, page_uids):
        self.generation += 1
        self.requests += 1
        self.pending = MeshSceneIdentity(
            self.stage.bid_ref, tuple(page_uids), self.generation
        )
        self.geometries = self.stage.geometries(page_uids)
        if not page_uids:
            self.deliver()

    def cancel_mesh_view_refresh(self):
        self.generation += 1
        self.pending = None

    def get_pending_mesh_scene_identity(self):
        return self.pending

    def deliver(self, failed=False):
        identity, self.pending = self.pending, None
        if identity is not None:
            self.failed = failed
            self.stage.coordinator._on_native_scene_updated(
                [] if failed else self.geometries, identity, failed
            )


class SceneStage:
    def __init__(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.bid_ref = BidRef("active.mdb", "bid-1")
        self.selected = [PAGES[0]]
        self.versions = dict.fromkeys(PAGES, 0)
        self.refreshing = False
        self.worker = MeshWorker(self)
        self.coordinator = self._make_coordinator()
        self.window = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.window)
        self.tabs = QtWidgets.QTabWidget()
        layout.addWidget(self.tabs)
        self.views = QtWidgets.QStackedWidget()
        self.viewer = OpenGLViewer(None, ColorService())
        self.viewer._ensure_renderer = self._ensure_renderer
        container = QtWidgets.QWidget()
        container_layout = QtWidgets.QVBoxLayout(container)
        container_layout.addWidget(self.viewer)
        self.views.addWidget(container)
        self.views.addWidget(QtWidgets.QWidget())
        self.tabs.addTab(QtWidgets.QWidget(), "Projects")
        self.tabs.addTab(self.views, "Takeoff")
        self.tabs.addTab(QtWidgets.QWidget(), "Summary")
        self.tabs.setCurrentIndex(TAB_INDEX_TAKEOFF)
        coordinator = self.coordinator
        coordinator._tab_widget = self.tabs
        coordinator._view_stack = self.views
        coordinator.opengl_viewer = self.viewer
        self.viewer.scene_frame_missing.connect(coordinator._on_scene_frame_missing)
        self.views.currentChanged.connect(coordinator._on_view_stack_changed)
        self.tabs.currentChanged.connect(coordinator._on_tab_changed)
        self.window.resize(400, 300)
        self.window.show()
        self.request()
        self.settle()

    def _make_coordinator(self):
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator._init_runtime_state()
        coordinator._plan_texture_provider = None
        coordinator.plan_view = None
        coordinator.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: self.bid_ref,
            clear_place_condition=lambda: None,
        )
        coordinator.project_data = SimpleNamespace(
            get_selected_page_uids=lambda: list(self.selected),
            get_bid_conditions=dict,
        )
        coordinator.ui_access_manager = FakeMeshAccess()
        coordinator.visualization_service = self.worker
        coordinator._nav = SimpleNamespace(is_refreshing=False)
        coordinator._placement = SimpleNamespace(force_exit=lambda: None)
        coordinator._toolbar = SimpleNamespace(
            set_select_checked=lambda: None, refresh=lambda: None
        )
        coordinator._sidebar = SimpleNamespace(
            update_conditions_quantities=lambda: None
        )
        coordinator._plan_view_signaler = FakeMeshPlanSignaler()
        coordinator._sync_page_info_status = lambda: None
        coordinator._update_export_menu_state = lambda: None
        coordinator._load_condition_summary = lambda: None
        coordinator._activate_takeoff_workspace = (
            coordinator._sync_embedded_renderer_exposure
        )
        return coordinator

    def _ensure_renderer(self):
        if self.viewer._destroyed:
            return False
        if self.viewer._renderer is None:
            self.viewer._renderer = FrameRenderer()
            self.viewer._resize_render_surface()
        return True

    @property
    def renderer(self):
        return self.viewer._renderer

    def geometries(self, page_uids):
        return [mesh_geometry(uid, 0.0, self.takeoff_uid(uid)) for uid in page_uids]

    def takeoff_uid(self, page_uid):
        return f"{self.bid_ref.bid_uid}/{page_uid}/{self.versions[page_uid]}"

    def request(self):
        self.coordinator._request_or_defer_mesh_refresh(list(self.selected))

    def show_2d(self):
        self.views.setCurrentIndex(VIEW_2D)

    def show_3d(self):
        self.views.setCurrentIndex(VIEW_3D)

    def show_tab(self, index):
        self.tabs.setCurrentIndex(index)

    def edit(self, page_uid):
        self.versions[page_uid] += 1
        self.coordinator._request_or_defer_mesh_refresh(
            list(self.selected), dirty_page_uids=[page_uid]
        )

    def select_pages(self, page_uids):
        if tuple(sorted(page_uids)) != tuple(sorted(self.selected)):
            self.selected = list(page_uids)
            self.request()

    def open_bid(self, bid_uid):
        self.bid_ref = BidRef("active.mdb", bid_uid)
        self.selected = []
        self.coordinator._begin_mesh_views_for_bid_load(self.bid_ref)
        self.select_pages([PAGES[0]])

    def settle(self):
        self.app.processEvents()
        for _ in range(4):
            if self.worker.pending is None:
                break
            self.worker.deliver()
            self.app.processEvents()

    def expected_frame(self):
        return tuple(self.takeoff_uid(uid) for uid in sorted(self.selected)) or (
            BACKGROUND
        )

    def shown_frame(self):
        frame = self.renderer.frame
        return frame if frame == BACKGROUND else tuple(sorted(frame))

    def problem(self):
        """What is wrong with the settled 3D view, or an empty string."""
        self.settle()
        if self.worker.pending is not None:
            return "the scene is refreshed over and over"
        if self.tabs.currentIndex() != TAB_INDEX_TAKEOFF or (
            self.views.currentIndex() != VIEW_3D
        ):
            return "" if self.renderer.suspended else "a hidden 3D view still renders"
        if self.worker.failed:
            blank = self.shown_frame() == BACKGROUND
            return (
                "a failed refresh blanks the view"
                if (blank and self.viewer._has_renderable_content())
                else ""
            )
        if self.shown_frame() != self.expected_frame():
            return f"shows {self.shown_frame()} instead of {self.expected_frame()}"
        return ""

    def close(self):
        self.viewer.cleanup()
        delete(self.window)
