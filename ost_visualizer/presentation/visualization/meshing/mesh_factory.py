import logging

from ....application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from ....domain.entities import shape as shapes
from ....domain.entities.condition import Condition
from ....domain.entities.takeoff import Takeoff
from ...texts import (
    MESH_FACTORY_LOG_DROP_STUB_UNION_FAILED_FOR_TAKEOFF,
    MESH_FACTORY_LOG_DROP_STUB_UNION_RAISED_FOR_TAKEOFF,
)
from ..core.boolean_operations import boolean_union
from ..core.geometry.takeoff_geometry import (
    point_takeoff_vertical_extent,
    resolve_point_takeoff_shape,
)
from ..core.mesh_generator import LinearMeshProfile, MeshData, MeshGenerator

_CURVED_POSITION_LENGTH = 6
_MIN_POLYGON_COORDINATES = 6
_MIN_POLYGON_VERTICES = 3
_POINT_COORDINATE_COUNT = 2


logger = logging.getLogger(__name__)


class MeshFactory:
    def __init__(self, coord_system: ICoordinateTransformer) -> None:
        self.mesh_generator = MeshGenerator(coord_system)

    def create_mesh_for_takeoff(
        self,
        takeoff: Takeoff,
        condition: Condition,
        holes: list[list[tuple]] | None = None,
    ) -> MeshData | None:
        position = takeoff.position
        if not position:
            return None
        if condition.is_linear:
            return self._create_linear_mesh(takeoff, condition, position)
        if condition.is_area:
            return self._create_area_mesh(takeoff, condition, position, holes)
        if condition.is_count or condition.is_attachment:
            return self._create_count_mesh(takeoff, condition, position)
        return None

    def _create_linear_mesh(
        self,
        takeoff: Takeoff,
        condition: Condition,
        position: list[float],
    ) -> MeshData | None:
        curve = takeoff.curve
        if curve >= 0 and len(position) >= _CURVED_POSITION_LENGTH:
            return self._create_curved_linear_mesh(takeoff, condition, position)
        if takeoff.has_valid_position:
            return self._create_straight_linear_mesh(takeoff, condition, position)
        return None

    def _create_straight_linear_mesh(
        self,
        takeoff,
        condition,
        position: list[float],
    ) -> MeshData | None:
        x1, y1, x2, y2 = position[:4]
        height = max(condition.height or 1, 1)
        thickness = max(condition.thickness or 1, 1)
        z_offset = condition.z_value or 0
        is_top = condition.is_top or False
        if is_top:
            z_offset = z_offset - height
        rise = condition.rise or 0
        run = condition.run or 0
        mesh = self.mesh_generator.generate_linear_mesh(
            x1,
            y1,
            x2,
            y2,
            height,
            thickness,
            z_offset,
            rise=rise if rise and run else None,
            run=run if rise and run else None,
        )
        if mesh and condition.drop_run and condition.drop_value:
            stub = self.mesh_generator.generate_drop_stub_mesh(
                x1,
                y1,
                x2,
                y2,
                LinearMeshProfile(
                    height,
                    thickness,
                    z_offset,
                    rise=rise if rise and run else None,
                    run=run if rise and run else None,
                ),
                condition.drop_value,
            )
            if stub:
                return self._union_with_drop_stub(takeoff, mesh, stub)
        return mesh

    @staticmethod
    def _union_with_drop_stub(takeoff, mesh: MeshData, stub: MeshData) -> MeshData:
        try:
            combined = boolean_union(mesh, stub, mesh.metadata)
        except Exception:
            logger.warning(
                MESH_FACTORY_LOG_DROP_STUB_UNION_RAISED_FOR_TAKEOFF.format(
                    uid=takeoff.uid
                ),
                exc_info=True,
            )
            return mesh
        if combined is None or not combined.faces:
            logger.warning(
                MESH_FACTORY_LOG_DROP_STUB_UNION_FAILED_FOR_TAKEOFF.format(
                    uid=takeoff.uid
                )
            )
            return mesh
        return combined

    def _create_curved_linear_mesh(
        self,
        takeoff,
        condition,
        position: list[float],
    ) -> MeshData | None:
        if len(position) < _CURVED_POSITION_LENGTH:
            return None
        x1, y1, x2, y2, cx, cy = position[:6]
        height = max(condition.height or 1, 1)
        thickness = max(condition.thickness or 1, 1)
        z_offset = condition.z_value or 0
        is_top = condition.is_top or False
        if is_top:
            z_offset = z_offset - height
        rise = condition.rise or 0
        run = condition.run or 0
        profile = LinearMeshProfile(
            height,
            thickness,
            z_offset,
            rise=rise if rise and run else None,
            run=run if rise and run else None,
        )
        mesh = self.mesh_generator.generate_curved_mesh(
            x1,
            y1,
            x2,
            y2,
            cx,
            cy,
            profile,
            position=position,
        )
        if mesh and condition.drop_run and condition.drop_value:
            stub = self.mesh_generator.generate_curved_drop_stub_mesh(
                x1,
                y1,
                x2,
                y2,
                cx,
                cy,
                profile,
                condition.drop_value,
                position=takeoff.position,
            )
            if stub:
                return self._union_with_drop_stub(takeoff, mesh, stub)
        return mesh

    def _create_area_mesh(
        self,
        takeoff: Takeoff,
        condition: Condition,
        position: list[float],
        holes: list[list[tuple]] | None = None,
    ) -> MeshData | None:
        thickness = max(condition.thickness or 1, 1)
        if len(position) < _MIN_POLYGON_COORDINATES:
            return None
        z_offset = condition.z_value or 0
        is_top = condition.is_top or False
        if is_top:
            z_offset = z_offset - thickness
        rise = condition.rise or 0
        run = condition.run or 0
        rotation = takeoff.rotation
        vertices = [
            (position[j], position[j + 1])
            for j in range(0, len(position), 2)
            if j + 1 < len(position)
        ]
        if len(vertices) < _MIN_POLYGON_VERTICES:
            return None
        return self.mesh_generator.generate_area_mesh(
            vertices,
            thickness,
            z_offset,
            holes=holes,
            rise=rise if rise and run else None,
            run=run if rise and run else None,
            rotation=rotation,
        )

    def _create_count_mesh(
        self,
        takeoff: Takeoff,
        condition: Condition,
        position: list[float],
    ) -> MeshData | None:
        if len(position) < _POINT_COORDINATE_COUNT:
            return None
        x, y = position[:2]
        shape_id, width, depth = resolve_point_takeoff_shape(condition)
        z_offset, height = point_takeoff_vertical_extent(condition)
        rotation = takeoff.rotation
        spec = shapes.ShapeSpec(shape_id, width, depth, rotation)
        return self._generate_count_mesh_from_spec(x, y, height, z_offset, spec)

    def _generate_count_mesh_from_spec(
        self,
        x: float,
        y: float,
        height: float,
        z_offset: float,
        spec: shapes.ShapeSpec,
    ) -> MeshData | None:
        if spec.shape_id == shapes.CIRCLE:
            return self.mesh_generator.generate_cylinder_mesh(
                x, y, spec.width, height, z_offset, spec.rotation
            )
        if spec.shape_id == shapes.ELLIPSE:
            return self.mesh_generator.generate_elliptical_cylinder_mesh(
                x, y, spec.width, spec.depth, height, z_offset, spec.rotation
            )
        if spec.shape_id == shapes.RHOMBUS:
            return self.mesh_generator.generate_rhombus_prism_mesh(
                x, y, spec.width, height, z_offset, spec.rotation
            )
        if spec.shape_id == shapes.TRIANGLE:
            return self.mesh_generator.generate_isosceles_triangle_prism_mesh(
                x, y, spec.width, spec.depth, height, z_offset, spec.rotation
            )
        if spec.is_polygon:
            sides, angle_offset = spec.polygon_params
            return self.mesh_generator.generate_polygon_prism_mesh(
                x, y, spec.width, height, sides, z_offset, spec.rotation, angle_offset
            )
        return self.mesh_generator.generate_count_mesh(
            x, y, spec.width, spec.depth, height, z_offset, spec.rotation
        )
