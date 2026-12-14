from collections.abc import Sequence
from typing import Protocol

from ..dtos.mesh_geometry_dto import MeshGeometry
from .i_exporter import IExportStrategy
from .i_mesh_generator import IMeshGenerator, MeshData


class IVisualizationProvider(Protocol):
    def get_mesh_generator(self) -> IMeshGenerator: ...
    def get_export_strategy(self, format_key: str) -> IExportStrategy | None: ...
    def get_available_formats(self) -> list[str]: ...
    def convert_meshes_to_geometries(
        self,
        meshes: Sequence[MeshData],
        mesh_colors: dict[str, str | dict[str, object]],
    ) -> list[MeshGeometry]: ...
