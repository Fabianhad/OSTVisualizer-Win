from __future__ import annotations

from typing import TYPE_CHECKING

from ..utils.position import parse_position as parse_position_text
from . import ost_coord_transform as _native

if TYPE_CHECKING:
    from ..dtos.page_render_info_dto import PageRenderInfo

_POINT_COORDINATE_COUNT = 2


Holes = list[list[tuple[float, float]]] | None


class OSTCoordinateSystem:
    PDF_POINTS_PER_INCH = 72.0

    def __init__(self, page_info: PageRenderInfo | None = None):
        self._page_info: PageRenderInfo = {}
        self._set_defaults()
        if page_info:
            self.update_page_info(page_info)

    def _set_defaults(self):
        self._page_info = {
            "scale_factor1": 1.0,
            "scale_factor2": 1.0,
            "rotation": 0,
            "flip_x": False,
            "flip_y": False,
            "width": 612.0,
            "height": 792.0,
            "view_scale": 1.0,
        }

    def update_page_info(self, page_info: PageRenderInfo) -> None:
        self._page_info.update(page_info)
        self._validate_page_info()

    def _validate_page_info(self):
        p = self._page_info
        p["scale_factor1"] = float(p.get("scale_factor1") or 1.0)
        p["scale_factor2"] = float(p.get("scale_factor2") or 1.0)
        p["rotation"] = int(p.get("rotation") or 0) % 360
        p["flip_x"] = bool(p.get("flip_x", False))
        p["flip_y"] = bool(p.get("flip_y", False))
        p["width"] = float(p.get("width") or 612.0)
        p["height"] = float(p.get("height") or 792.0)
        p["view_scale"] = float(p.get("view_scale") or 1.0)

    @property
    def page_info(self) -> PageRenderInfo:
        return self._page_info

    @property
    def sf1(self) -> float:
        return self._page_info["scale_factor1"]

    @property
    def sf2(self) -> float:
        return self._page_info["scale_factor2"]

    @property
    def rotation(self) -> int:
        return self._page_info["rotation"]

    @property
    def flip_x(self) -> bool:
        return self._page_info["flip_x"]

    @property
    def flip_y(self) -> bool:
        return self._page_info["flip_y"]

    @property
    def width(self) -> float:
        return self._page_info["width"]

    @property
    def height(self) -> float:
        return self._page_info["height"]

    @property
    def view_scale(self) -> float:
        return self._page_info["view_scale"]

    @property
    def scale_ratio(self) -> float:
        if self.sf1 == 0:
            return 1.0
        return self.sf2 / self.sf1

    def ost_to_real_units(self, ost_coord: float) -> float:
        ratio = self.scale_ratio
        if ratio == 0:
            return ost_coord
        return ost_coord / ratio

    def ost_to_pdf_points(self, ost_coord: float) -> float:
        return self.ost_to_real_units(ost_coord) * self.PDF_POINTS_PER_INCH

    def ost_to_screen_pixels(self, ost_coord: float) -> float:
        return self.ost_to_pdf_points(ost_coord) * self.view_scale

    def pdf_points_to_screen_pixels(self, pdf_points: float) -> float:
        return pdf_points * self.view_scale

    def transform_to_2d(self, ost_x: float, ost_y: float) -> tuple[float, float]:
        return _native.transform_to_2d(ost_x, ost_y, self.scale_ratio, self.view_scale)

    def transform_to_3d(self, ost_x: float, ost_y: float) -> tuple[float, float]:
        if self.rotation or self.flip_x or self.flip_y:
            return self._transform_page_vertices_to_3d([(ost_x, ost_y)])[0]
        return _native.transform_to_3d(ost_x, ost_y, self.scale_ratio)

    def transform_vertices_to_3d(
        self, vertices: list[tuple[float, float]]
    ) -> list[tuple[float, float]]:
        if self.rotation or self.flip_x or self.flip_y:
            return self._transform_page_vertices_to_3d(vertices)
        return _native.transform_vertices_to_3d(vertices, self.scale_ratio)

    def transform_holes_to_3d(self, holes: Holes) -> Holes:
        if not holes:
            return None
        if self.rotation or self.flip_x or self.flip_y:
            return [self._transform_page_vertices_to_3d(hole) for hole in holes]
        return _native.transform_holes_to_3d(holes, self.scale_ratio)

    def _transform_page_vertices_to_3d(
        self, vertices: list[tuple[float, float]]
    ) -> list[tuple[float, float]]:
        if not vertices:
            return []
        position = [coordinate for vertex in vertices for coordinate in vertex]
        pdf_vertices = self.ost_to_pdf_coordinates(position, self._page_info)
        page_width_ost = self.width / self.PDF_POINTS_PER_INCH * self.scale_ratio
        page_height_ost = self.height / self.PDF_POINTS_PER_INCH * self.scale_ratio
        page_corners = self.ost_to_pdf_coordinates(
            [
                0.0,
                0.0,
                page_width_ost,
                0.0,
                page_width_ost,
                page_height_ost,
                0.0,
                page_height_ost,
            ],
            self._page_info,
        )
        output_height = max(point[1] for point in page_corners)
        return [
            (
                -pdf_x / self.PDF_POINTS_PER_INCH,
                (output_height - pdf_y) / self.PDF_POINTS_PER_INCH,
            )
            for pdf_x, pdf_y in pdf_vertices
        ]

    def transform_vertices_to_2d(self, position: list[float]) -> list[float]:
        if not position or len(position) < _POINT_COORDINATE_COUNT:
            return position
        return _native.transform_vertices_to_2d(
            position, self.scale_ratio, self.view_scale
        )

    @staticmethod
    def parse_position(position: str | list[float] | None) -> list[float]:
        if position is None:
            return []
        if isinstance(position, (list, tuple)):
            return [float(x) for x in position]
        if isinstance(position, str):
            return parse_position_text(position)
        return []

    @staticmethod
    def ost_to_pdf_coordinates(
        ost_position: list[float], page_info: PageRenderInfo
    ) -> list[tuple[float, float]]:
        if len(ost_position) < _POINT_COORDINATE_COUNT:
            return []
        return _native.ost_to_pdf_coordinates(
            ost_position,
            float(page_info.get("width", 612.0)),
            float(page_info.get("height", 792.0)),
            float(page_info.get("scale_factor1", 1.0)),
            float(page_info.get("scale_factor2", 1.0)),
            int(page_info.get("rotation", 0)),
            bool(page_info.get("flip_x", False)),
            bool(page_info.get("flip_y", False)),
        )
