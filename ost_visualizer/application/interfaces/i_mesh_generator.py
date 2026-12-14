from typing import Any, Protocol

from ...domain.dtos.page_render_info_dto import PageRenderInfo
from ...domain.entities.condition import Condition
from ...domain.entities.config import Config
from ...domain.entities.takeoff import Takeoff


class MeshData:
    def __init__(
        self,
        vertices: list[tuple[float, float, float]],
        faces: list[tuple[int, int, int]],
        edges: list[tuple[int, int]] | None = None,
        metadata: dict[str, Any] | None = None,
    ):
        self.vertices = vertices
        self.faces = faces
        self.edges = edges or []
        self.metadata = metadata or {}

    def __bool__(self):
        return bool(self.vertices and self.faces)


class IMeshGenerator(Protocol):
    def generate_meshes(
        self,
        bid_conditions: dict[str, Condition],
        bid_takeoffs: list[Takeoff],
        page_area_selections: dict[str, str | None] | None = None,
        display_mode: str = Config.DISPLAY_MODE_SOLID,
        grayscale_enabled: bool = True,
        *,
        inactive_object_color: str,
        page_infos: dict[str, PageRenderInfo] | None = None,
    ) -> tuple[
        list[MeshData],
        dict[str, str | dict[str, object]],
        tuple[float, float, float, float, float, float],
    ]: ...
