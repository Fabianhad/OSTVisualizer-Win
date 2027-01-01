from abc import ABC, abstractmethod
from itertools import count
from typing import TYPE_CHECKING

from ....application.interfaces.i_color_service import IColorService
from ....application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from ....application.interfaces.i_takeoff_domain_service import ITakeoffDomainService
from ....domain.entities.condition import Condition
from ....domain.entities.config import Config
from ....domain.entities.takeoff import Takeoff
from ..core.boolean_operations import apply_boolean_operations
from ..core.mesh_generator import MeshData
from ..meshing.mesh_builder import get_holes_for_takeoff
from ..meshing.mesh_factory import MeshFactory

if TYPE_CHECKING:
    from ....domain.dtos.mesh_metadata_dto import MeshMetadata

_INACTIVE_NAME_SUFFIX = "_Inactive"
MAX_MATERIAL_NAME_LENGTH = 255
_CONTROL_CHARACTERS = dict.fromkeys((*range(0x20), 0x7F), "_")


class BaseExporter(ABC):
    def __init__(
        self,
        coord_system: ICoordinateTransformer,
        color_service: IColorService,
        takeoff_service: ITakeoffDomainService,
    ):
        self._coord_system = coord_system
        self._color_service = color_service
        self._takeoff_service = takeoff_service
        self.mesh_factory = MeshFactory(coord_system)
        self.area_holes_map = {}
        self.processed_mesh_cache = {}

    def cleanup(self) -> None:
        if self.area_holes_map:
            self.area_holes_map.clear()
        self.area_holes_map = {}
        if self.processed_mesh_cache:
            self.processed_mesh_cache.clear()
        self.processed_mesh_cache = {}
        self.mesh_factory = None

    def export(
        self,
        bid_conditions: dict[str, Condition],
        bid_takeoffs: list[Takeoff],
        output_path: str,
        display_mode: str = Config.DISPLAY_MODE_SOLID,
        grayscale_enabled: bool = True,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> bool:
        exportable_takeoffs = None
        hierarchy_map = None
        color_map = None
        takeoffs_by_group = None
        materials_info = None
        try:
            exportable_takeoffs = self._filter_exportable_takeoffs(
                bid_takeoffs, bid_conditions
            )
            if not exportable_takeoffs:
                return False
            exportable_takeoffs, self.area_holes_map = (
                self._takeoff_service.group_area_takeoffs_with_holes(
                    exportable_takeoffs, bid_conditions
                )
            )
            hierarchy_map, color_map = self._color_service.get_color_mapping(
                bid_conditions, exportable_takeoffs, display_mode, grayscale_enabled
            )
            takeoffs_by_group, materials_info = self._prepare_hierarchical_export(
                exportable_takeoffs,
                bid_conditions,
                color_map,
                display_mode,
                page_area_selections=page_area_selections,
                inactive_object_color=inactive_object_color,
            )
            self._apply_boolean_operations(takeoffs_by_group)
            if not self.processed_mesh_cache:
                return False
            write_result = self._write_output(
                output_path,
                takeoffs_by_group,
                materials_info,
                bid_conditions,
                display_mode,
            )
            return write_result is not False
        finally:
            if exportable_takeoffs is not None:
                exportable_takeoffs.clear()
            if hierarchy_map is not None:
                hierarchy_map.clear()
            if color_map is not None:
                color_map.clear()
            if takeoffs_by_group is not None:
                takeoffs_by_group.clear()
            if materials_info is not None:
                materials_info.clear()
            self.cleanup()

    def _filter_exportable_takeoffs(
        self, bid_takeoffs: list[Takeoff], bid_conditions: dict[str, Condition]
    ) -> list[Takeoff]:
        return [
            t
            for t in bid_takeoffs
            if (c_uid := t.condition_uid) in bid_conditions
            and bid_conditions[c_uid].condition_type in [0, 1, 2, 3]
        ]

    def _prepare_hierarchical_export(
        self,
        exportable_takeoffs,
        bid_conditions,
        condition_color_map,
        display_mode: str,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> tuple[dict, dict]:
        colored_by_condition: dict[str, list[tuple[Takeoff, str]]] = {}
        for takeoff in exportable_takeoffs:
            condition_uid = takeoff.condition_uid
            condition = bid_conditions[condition_uid]
            color_entry = self._color_service.get_color_for_takeoff(
                takeoff,
                condition,
                condition_color_map,
                display_mode,
                page_area_selections,
                inactive_object_color=inactive_object_color,
            )
            colored_by_condition.setdefault(condition_uid, []).append(
                (takeoff, color_entry.hex)
            )
        material_names = {}
        used_names = set()
        for uid in colored_by_condition:
            material_name = self._material_name(uid, bid_conditions[uid])
            if material_name.casefold() in used_names:
                material_name = self._unused_material_name(
                    material_name, "", used_names
                )
            used_names.add(material_name.casefold())
            material_names[uid] = material_name
        takeoffs_by_group = {}
        materials_info = {}
        for uid, colored_takeoffs in colored_by_condition.items():
            condition = bid_conditions[uid]
            takeoffs_by_color = self._takeoffs_by_color(colored_takeoffs)
            for hex_color, takeoffs in takeoffs_by_color.items():
                material_name = material_names[uid]
                if len(takeoffs_by_color) > 1 and hex_color == inactive_object_color:
                    material_name = self._unused_material_name(
                        material_name, _INACTIVE_NAME_SUFFIX, used_names
                    )
                    used_names.add(material_name.casefold())
                group_key = (uid, hex_color)
                materials_info[group_key] = (
                    material_name,
                    self._condition_label(uid, condition),
                    hex_color,
                )
                takeoffs_by_group[group_key] = [
                    (takeoff, condition) for takeoff in takeoffs
                ]
        return takeoffs_by_group, materials_info

    @staticmethod
    def _takeoffs_by_color(
        colored_takeoffs: list[tuple[Takeoff, str]],
    ) -> dict[str, list[Takeoff]]:
        first_written_color = next(
            (
                hex_color
                for takeoff, hex_color in colored_takeoffs
                if not takeoff.is_negative
            ),
            None,
        )
        takeoffs_by_color: dict[str, list[Takeoff]] = {}
        for takeoff, hex_color in colored_takeoffs:
            written_color = first_written_color if takeoff.is_negative else hex_color
            takeoffs_by_color.setdefault(written_color or hex_color, []).append(takeoff)
        return takeoffs_by_color

    @staticmethod
    def _condition_label(condition_uid: str, condition: Condition) -> str:
        return condition.name or f"Condition_{condition_uid}"

    def _material_name(self, condition_uid: str, condition: Condition) -> str:
        cdn_type = condition.cdn_type_name or "Unknown"
        label = self._condition_label(condition_uid, condition)
        return self._sanitize_material_name(f"{cdn_type}_{label}_{condition_uid[:8]}")

    @staticmethod
    def _unused_material_name(
        material_name: str, name_suffix: str, used_names: set[str]
    ) -> str:
        suffixes = (
            name_suffix if number == 1 else f"{name_suffix}_{number}"
            for number in count(1)
        )
        candidates = (
            material_name[: MAX_MATERIAL_NAME_LENGTH - len(suffix)] + suffix
            for suffix in suffixes
        )
        return next(name for name in candidates if name.casefold() not in used_names)

    def _apply_boolean_operations(self, takeoffs_by_group: dict) -> None:
        meshes_with_metadata: list[tuple[MeshData, MeshMetadata]] = []
        for pairs in takeoffs_by_group.values():
            for takeoff, condition in pairs:
                takeoff_uid = takeoff.uid
                mesh = self._generate_mesh_for_takeoff(takeoff, condition)
                if mesh and mesh.vertices and mesh.faces:
                    is_negative = takeoff.is_negative
                    metadata: MeshMetadata = {
                        "IsNegativeQuantity": is_negative,
                        "condition_type": condition.condition_type,
                        "takeoff_uid": takeoff_uid,
                    }
                    meshes_with_metadata.append((mesh, metadata))
        if not meshes_with_metadata:
            return
        processed_meshes = apply_boolean_operations(meshes_with_metadata)
        for mesh, metadata in processed_meshes:
            takeoff_uid = metadata.get("takeoff_uid", "")
            if takeoff_uid:
                self.processed_mesh_cache[takeoff_uid] = mesh

    @staticmethod
    def _sanitize_material_name(name: str) -> str:
        sanitized = (
            name.replace(" ", "_")
            .replace('"', "")
            .replace("'", "")
            .replace(",", "")
            .replace("/", "_")
            .replace("\\", "_")
            .replace(":", "_")
            .replace(";", "_")
            .replace("*", "_")
            .replace("?", "_")
            .replace("<", "_")
            .replace(">", "_")
            .replace("|", "_")
            .replace(".", "_")
            .replace("(", "_")
            .replace(")", "_")
            .replace("[", "_")
            .replace("]", "_")
            .replace("{", "_")
            .replace("}", "_")
            .translate(_CONTROL_CHARACTERS)
        )
        if sanitized and sanitized[0].isdigit():
            sanitized = "Mat_" + sanitized
        return sanitized or "Unknown"

    def _generate_mesh_for_takeoff(
        self,
        takeoff: Takeoff,
        condition: Condition,
    ) -> MeshData | None:
        takeoff_uid = takeoff.uid
        if takeoff_uid in self.processed_mesh_cache:
            return self.processed_mesh_cache[takeoff_uid]
        holes = get_holes_for_takeoff(takeoff_uid, self.area_holes_map)
        return self.mesh_factory.create_mesh_for_takeoff(takeoff, condition, holes)

    def _exported_mesh_for_takeoff(self, takeoff: Takeoff) -> MeshData | None:
        return self.processed_mesh_cache.get(takeoff.uid)

    @abstractmethod
    def _write_output(
        self,
        output_path: str,
        takeoffs_by_group: dict,
        materials_info: dict,
        bid_conditions: dict,
        display_mode: str,
    ): ...
