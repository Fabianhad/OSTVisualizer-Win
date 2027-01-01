import errno
import os

from ....domain.entities.condition import Condition
from ..core import ost_geometry
from ..utils.replaced_files import files_replaced_on_success
from . import ost_dxf
from .base_exporter import MAX_MATERIAL_NAME_LENGTH, BaseExporter

_CHARACTERS_REFUSED_IN_LAYER_NAMES = str.maketrans(dict.fromkeys('",=`', "_"))
_KEPT_NAME_END_LENGTH = len("_12345678")


def _save_failure(path: str) -> OSError:
    return OSError(errno.EIO, os.strerror(errno.EIO), path)


class DXFExporter(BaseExporter):
    def __init__(self, coord_system, color_service, takeoff_service):
        super().__init__(coord_system, color_service, takeoff_service)
        self.native_writer = ost_dxf.DXFWriter()

    def _material_name(self, condition_uid: str, condition: Condition) -> str:
        name = super()._material_name(condition_uid, condition)
        if len(name) <= MAX_MATERIAL_NAME_LENGTH:
            return name
        start = name[: MAX_MATERIAL_NAME_LENGTH - _KEPT_NAME_END_LENGTH]
        return start + name[-_KEPT_NAME_END_LENGTH:]

    @staticmethod
    def _sanitize_material_name(name: str) -> str:
        return BaseExporter._sanitize_material_name(
            name.translate(_CHARACTERS_REFUSED_IN_LAYER_NAMES)
        )

    def _write_output(
        self,
        output_path: str,
        takeoffs_by_group: dict,
        materials_info: dict,
        bid_conditions: dict,
        display_mode: str,
    ):
        self.native_writer.clear()
        for material_name, _, hex_color in materials_info.values():
            self.native_writer.add_layer(material_name, hex_color)
        for key, pairs in takeoffs_by_group.items():
            if key not in materials_info:
                continue
            material_name = materials_info[key][0]
            for takeoff, _condition in pairs:
                if takeoff.is_negative:
                    continue
                mesh_data = self._exported_mesh_for_takeoff(takeoff)
                if mesh_data:
                    clean_data = ost_geometry.extract_feature_edges(mesh_data, 0.1)
                    vertices = clean_data.get("vertices", [])
                    edges = clean_data.get("edges", [])
                    for edge in edges:
                        v1 = vertices[edge[0]]
                        v2 = vertices[edge[1]]
                        self.native_writer.add_line(v1, v2, material_name)
        with files_replaced_on_success(output_path) as (written_path,):
            if not self.native_writer.save(written_path):
                raise _save_failure(output_path)
        return True
