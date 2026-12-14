from typing import TextIO

from ...core.mesh_generator import MeshData


class OBJMeshWriter:
    def __init__(self):
        self.vertex_index = 1

    def reset_index(self):
        self.vertex_index = 1

    def write_mesh(
        self,
        file_handle: TextIO,
        mesh_data: MeshData,
        material_name: str,
    ) -> int:
        if not mesh_data or not mesh_data.vertices:
            return self.vertex_index
        transformed_vertices = self._transform_vertices(mesh_data.vertices)
        file_handle.writelines(
            f"v {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n" for v in transformed_vertices
        )
        for face in mesh_data.faces:
            vi = self.vertex_index
            file_handle.write(f"f {face[0] + vi} {face[1] + vi} {face[2] + vi}\n")
        result_index = self.vertex_index + len(transformed_vertices)
        self.vertex_index = result_index
        return result_index

    @staticmethod
    def _transform_vertices(
        vertices: list[tuple[float, float, float]],
    ) -> list[tuple[float, float, float]]:
        return [(v[0], v[2], -v[1]) for v in vertices]
