import contextlib
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from ...application.dtos.mesh_geometry_dto import MeshGeometry


class QtSceneNotifier(QObject):
    _scene_ready = Signal(list, int, bool)
    _full_refresh = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._on_scene_ready: Callable[[list[MeshGeometry], int, bool], None] | None = (
            None
        )
        self._on_full_refresh: Callable[[str], None] | None = None

    def set_handlers(
        self,
        on_scene_ready: Callable[[list[MeshGeometry], int, bool], None],
        on_full_refresh: Callable[[str], None],
    ) -> None:
        if self._on_scene_ready is not None:
            with contextlib.suppress(TypeError, RuntimeError):
                self._scene_ready.disconnect(self._on_scene_ready)
        if self._on_full_refresh is not None:
            with contextlib.suppress(TypeError, RuntimeError):
                self._full_refresh.disconnect(self._on_full_refresh)
        self._on_scene_ready = on_scene_ready
        self._on_full_refresh = on_full_refresh
        self._scene_ready.connect(on_scene_ready)
        self._full_refresh.connect(on_full_refresh)

    def notify_scene_ready(
        self,
        geometries: list[MeshGeometry],
        gen_id: int,
        scene_failed: bool,
    ) -> None:
        self._scene_ready.emit(geometries, gen_id, scene_failed)

    def notify_full_refresh(self, file_path: str) -> None:
        self._full_refresh.emit(file_path)

    def cleanup(self) -> None:
        self.blockSignals(True)
        if self._on_scene_ready is not None:
            with contextlib.suppress(TypeError, RuntimeError):
                self._scene_ready.disconnect(self._on_scene_ready)
            self._on_scene_ready = None
        if self._on_full_refresh is not None:
            with contextlib.suppress(TypeError, RuntimeError):
                self._full_refresh.disconnect(self._on_full_refresh)
            self._on_full_refresh = None
