from __future__ import annotations

from typing import TYPE_CHECKING

from ....domain.entities.config import Config
from ..core.boolean_operations import apply_boolean_operations
from .mesh_factory import MeshFactory
from .tower_crane import tower_crane_placement

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ....application.interfaces.i_color_service import IColorService
    from ....application.interfaces.i_coordinate_transformer import (
        ICoordinateTransformer,
    )
    from ....application.interfaces.i_takeoff_domain_service import (
        ITakeoffDomainService,
    )
    from ....domain.dtos.mesh_metadata_dto import MeshMetadata
    from ....domain.dtos.tower_crane_placement_dto import TowerCranePlacement
    from ....domain.entities.condition import Condition
    from ....domain.entities.takeoff import Takeoff
    from ..core.mesh_generator import MeshData

_MIN_POLYGON_COORDINATES = 6
_MIN_POLYGON_VERTICES = 3


Bounds = tuple[float, float, float, float, float, float]


def calculate_mesh_bounds(meshes) -> Bounds:
    all_vertices = []
    for item in meshes:
        mesh = item[0] if isinstance(item, tuple) else item
        if mesh and mesh.vertices:
            all_vertices.extend(mesh.vertices)
    if not all_vertices:
        return (-1000, 1000, -1000, 1000, -10, 10)
    xs = [v[0] for v in all_vertices]
    ys = [v[1] for v in all_vertices]
    zs = [v[2] for v in all_vertices]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def _filter_valid_takeoffs(
    takeoffs: list[Takeoff], bid_conditions: dict[str, Condition]
) -> list[Takeoff]:
    return [takeoff for takeoff in takeoffs if takeoff.condition_uid in bid_conditions]


def get_holes_for_takeoff(
    takeoff_uid: str, area_holes_map: dict[str, list[Takeoff]]
) -> list[list[tuple]] | None:
    child_takeoffs = area_holes_map.get(takeoff_uid, [])
    if not child_takeoffs:
        return None
    holes = []
    for child_takeoff in child_takeoffs:
        child_position = child_takeoff.position
        if len(child_position) < _MIN_POLYGON_COORDINATES:
            continue
        hole_vertices = [
            (child_position[i], child_position[i + 1])
            for i in range(0, len(child_position), 2)
            if i + 1 < len(child_position)
        ]
        if len(hole_vertices) >= _MIN_POLYGON_VERTICES:
            holes.append(hole_vertices)
    return holes or None


def _create_mesh(
    takeoff: Takeoff,
    condition: Condition,
    area_holes_map: dict[str, list[Takeoff]],
    mesh_factory: MeshFactory,
) -> MeshData | None:
    takeoff_uid = takeoff.uid
    holes = get_holes_for_takeoff(takeoff_uid, area_holes_map)
    return mesh_factory.create_mesh_for_takeoff(takeoff, condition, holes)


def _apply_page_transform(
    mesh: MeshData, coord_system: ICoordinateTransformer
) -> MeshData:
    page_info = coord_system.page_info
    if not (
        int(page_info.get("rotation", 0))
        or bool(page_info.get("flip_x", False))
        or bool(page_info.get("flip_y", False))
    ):
        return mesh
    transformed_vertices = []
    for world_x, world_y, world_z in mesh.vertices:
        transformed_x, transformed_y = coord_system.transform_to_3d(-world_x, world_y)
        transformed_vertices.append((transformed_x, transformed_y, world_z))
    mesh.vertices = transformed_vertices
    if bool(page_info.get("flip_x", False)) != bool(page_info.get("flip_y", False)):
        mesh.faces = [face[::-1] for face in mesh.faces]
    return mesh


def process_takeoffs_to_meshes(
    bid_conditions: dict[str, Condition],
    bid_takeoffs: list[Takeoff],
    coord_system: ICoordinateTransformer,
    color_service: IColorService,
    takeoff_service: ITakeoffDomainService,
    page_area_selections: dict[str, str | None] | None = None,
    *,
    inactive_object_color: str,
    display_mode: str = Config.DISPLAY_MODE_SOLID,
    grayscale_enabled: bool = True,
    coordinate_systems_by_page: Mapping[str, ICoordinateTransformer] | None = None,
) -> tuple[list[MeshData], dict[str, dict[str, object] | str], Bounds]:
    if not bid_takeoffs:
        return [], {}, calculate_mesh_bounds([])
    mesh_factory = MeshFactory(coord_system)
    _hierarchy_map, color_map = color_service.get_color_mapping(
        bid_conditions, bid_takeoffs, display_mode, grayscale_enabled
    )
    exportable_takeoffs, area_holes_map = (
        takeoff_service.group_area_takeoffs_with_holes(bid_takeoffs, bid_conditions)
    )
    takeoffs_by_type = takeoff_service.group_takeoffs_by_type(
        bid_conditions, exportable_takeoffs
    )
    filtered_area_takeoffs = takeoffs_by_type.get(1, [])
    meshes_with_metadata: list[tuple[MeshData, MeshMetadata]] = []
    mesh_colors_temp: dict[int, tuple[str, float]] = {}
    crane_by_takeoff: dict[str, TowerCranePlacement] = {}
    temp_idx = 0
    processing_order = [
        (1, filtered_area_takeoffs),
        (0, takeoffs_by_type.get(0, [])),
        (2, takeoffs_by_type.get(2, [])),
        (3, takeoffs_by_type.get(3, [])),
    ]
    for _, type_takeoffs in processing_order:
        if not type_takeoffs:
            continue
        valid_takeoffs = _filter_valid_takeoffs(type_takeoffs, bid_conditions)
        for takeoff in valid_takeoffs:
            condition_uid = takeoff.condition_uid
            condition = bid_conditions[condition_uid]
            color_hex, opacity = color_service.get_color_for_takeoff(
                takeoff,
                condition,
                color_map,
                display_mode,
                page_area_selections,
                inactive_object_color=inactive_object_color,
            )
            mesh = _create_mesh(takeoff, condition, area_holes_map, mesh_factory)
            page_coord_system = (coordinate_systems_by_page or {}).get(
                str(takeoff.page_uid)
            )
            if mesh is not None and page_coord_system is not None:
                mesh = _apply_page_transform(mesh, page_coord_system)
            if mesh and mesh.vertices and mesh.faces:
                is_negative = takeoff.is_negative
                metadata: MeshMetadata = {
                    "IsNegativeQuantity": is_negative,
                    "condition_type": condition.condition_type,
                    "color": color_hex,
                    "opacity": opacity,
                    "condition_uid": condition_uid,
                    "takeoff_uid": takeoff.uid,
                    "page_uid": takeoff.page_uid or "",
                }
                meshes_with_metadata.append((mesh, metadata))
                mesh_colors_temp[temp_idx] = (color_hex, opacity)
                temp_idx += 1
                if condition.has_tower_crane:
                    crane = tower_crane_placement(
                        takeoff,
                        condition,
                        coord_system,
                        page_coord_system,
                        inactive=color_service.is_inactive_area_takeoff(
                            takeoff, page_area_selections
                        ),
                    )
                    if crane is not None:
                        crane_by_takeoff[str(takeoff.uid)] = crane
    meshes_with_metadata = apply_boolean_operations(meshes_with_metadata)
    meshes: list[MeshData] = []
    mesh_colors: dict[str, dict[str, object] | str] = {}
    for mesh_idx, (mesh, metadata) in enumerate(meshes_with_metadata):
        meshes.append(mesh)
        entry: dict[str, object] = {
            "color": metadata["color"],
            "opacity": metadata["opacity"],
            "condition_uid": metadata.get("condition_uid", ""),
            "takeoff_uid": metadata.get("takeoff_uid", ""),
            "page_uid": metadata.get("page_uid", ""),
        }
        crane = crane_by_takeoff.pop(str(metadata.get("takeoff_uid", "")), None)
        if crane is not None:
            entry["tower_crane"] = crane
        mesh_colors[f"mesh_{mesh_idx}"] = entry
    bounds = calculate_mesh_bounds(meshes)
    return meshes, mesh_colors, bounds
