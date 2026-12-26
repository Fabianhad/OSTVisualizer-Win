import os
from pathlib import Path

from ....application.interfaces.i_color_service import IColorService
from ..utils.replaced_files import files_replaced_on_success
from .adapters.obj_writer import OBJMeshWriter
from .base_exporter import BaseExporter


def _comment_text(text: str) -> str:
    return text.replace("\r", " ").replace("\n", " ")


class OBJExporter(BaseExporter):
    def __init__(self, coord_system, color_service: IColorService, takeoff_service):
        super().__init__(coord_system, color_service, takeoff_service)
        self.obj_writer = OBJMeshWriter()

    def cleanup(self) -> None:
        self.obj_writer = None
        super().cleanup()

    def _write_output(
        self,
        output_path: str,
        takeoffs_by_group: dict,
        materials_info: dict,
        bid_conditions: dict,
        display_mode: str,
    ):
        base_name = Path(output_path).stem
        output_dir = os.path.dirname(output_path) or "."
        mtl_filename = base_name + ".mtl"
        mtl_path = os.path.join(output_dir, mtl_filename)
        with files_replaced_on_success(mtl_path, output_path) as (new_mtl, new_obj):
            self._write_mtl_file(new_mtl, materials_info, display_mode)
            self._write_obj_file(
                new_obj, takeoffs_by_group, materials_info, bid_conditions, mtl_filename
            )

    def _write_mtl_file(self, mtl_path: str, materials_info: dict, display_mode: str):
        with open(mtl_path, "w", encoding="utf-8") as mtl:
            mtl.write("# Created by OST Visualizer\n")
            mtl.write(f"# Display Mode: {display_mode}\n")
            mtl.write(f"# Materials: {len(materials_info)}\n\n")
            for (
                material_name,
                original_name,
                hex_color,
            ) in materials_info.values():
                mtl.write(f"newmtl {material_name}\n")
                mtl.write(f"# {_comment_text(original_name)}\n")
                r, g, b = self._color_service.hex_to_rgb(hex_color)
                mtl.write(f"Kd {r:.6f} {g:.6f} {b:.6f}\n")
                mtl.write("Ka 0.200000 0.200000 0.200000\n")
                mtl.write("Ks 0.500000 0.500000 0.500000\n")
                mtl.write("Ns 20.000000\n")
                mtl.write("Ni 1.000000\n")
                mtl.write("d 1.000000\n")
                mtl.write("illum 2\n\n")

    def _write_obj_file(
        self,
        output_path: str,
        takeoffs_by_group: dict,
        materials_info: dict,
        bid_conditions: dict,
        mtl_filename: str,
    ):
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("# Created by OST Visualizer\n")
            f.write(f"mtllib {mtl_filename}\n\n")
            self.obj_writer.reset_index()
            for key, pairs in takeoffs_by_group.items():
                material_name, original_name, _ = materials_info[key]
                f.write(f"# {_comment_text(original_name)}\n")
                f.write(f"g {material_name}\n")
                f.write(f"usemtl {material_name}\n")
                for takeoff, _condition in pairs:
                    if takeoff.is_negative:
                        continue
                    mesh_data = self._exported_mesh_for_takeoff(takeoff)
                    if mesh_data:
                        self.obj_writer.write_mesh(f, mesh_data, material_name)
                        mesh_data.vertices.clear()
                        mesh_data.faces.clear()
                        mesh_data.edges.clear()
                        mesh_data.metadata.clear()
                        del mesh_data
                f.write("\n")
