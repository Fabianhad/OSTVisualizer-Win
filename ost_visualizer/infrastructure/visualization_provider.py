import math
from collections.abc import Sequence

from ..application.dtos.mesh_geometry_dto import MeshGeometry
from ..application.dtos.page_visualization_page_dto import PageVisualizationPageDto
from ..application.dtos.scene_data_dto import ScenePageImageLayer
from ..application.interfaces.i_color_service import IColorService
from ..application.interfaces.i_coordinate_transformer_factory import (
    ICoordinateTransformerFactory,
)
from ..application.interfaces.i_exporter import IExportStrategy
from ..application.interfaces.i_html_renderer import IHtmlRenderer
from ..application.interfaces.i_mesh_generator import IMeshGenerator, MeshData
from ..application.interfaces.i_takeoff_domain_service import ITakeoffDomainService
from ..application.interfaces.i_visualization_provider import IVisualizationProvider
from ..domain.entities.area import BidArea
from ..domain.entities.condition import Condition
from ..domain.entities.config import Config
from ..domain.entities.elevation_callout import (
    DEFAULT_ELEVATION_CALLOUT_SETTINGS,
    ElevationCalloutSettings,
)
from ..domain.entities.layer import BidLayer
from ..domain.entities.takeoff import Takeoff
from ..presentation.visualization.exporters.dxf_exporter import DXFExporter
from ..presentation.visualization.exporters.fbx_exporter import FBXExporter
from ..presentation.visualization.exporters.obj_exporter import OBJExporter
from ..presentation.visualization.factories.coordinate_transformer_factory import (
    CoordinateTransformerFactory,
)
from ..presentation.visualization.meshing.mesh_builder import process_takeoffs_to_meshes
from ..presentation.visualization.renderers.threejs.threejs_renderer import (
    visualize_with_threejs,
)
from ..presentation.visualization.services.color_service import ColorService
from ..presentation.visualization.utils.mesh import meshes_to_geometries
from ..shared.texts import (
    EXPORT_SERVICE_TITLE_3D_VIEW,
    I_HTML_RENDERER_TITLE_3D_VISUALIZATION,
    VISUALIZATION_PROVIDER_LABEL_EXPORT_PAGES,
    VISUALIZATION_PROVIDER_LABEL_MORE_PAGES_FILE_NAME,
    VISUALIZATION_PROVIDER_LABEL_ONE_PAGE_FILE_NAME,
    VISUALIZATION_PROVIDER_LABEL_TWO_PAGES_FILE_NAME,
    VISUALIZATION_PROVIDER_MESSAGE_EXPORT_PAGE_AS,
    VISUALIZATION_PROVIDER_MESSAGE_EXPORT_PAGES_AS,
)
from .utils.filename import sanitize_filename

_PAGE_PAIR_COUNT = 2
_MIN_TRUNCATED_PROJECT_LENGTH = 10


_MAX_EXPORT_FILENAME_LENGTH = 255
_EXPORTABLE_CONDITION_TYPES = frozenset(
    {
        Condition.TYPE_LINEAR,
        Condition.TYPE_AREA,
        Condition.TYPE_COUNT,
        Condition.TYPE_ATTACHMENT,
    }
)


def _export_dialog_title(format_name: str, page_count: int) -> str:
    if page_count == 1:
        return VISUALIZATION_PROVIDER_MESSAGE_EXPORT_PAGE_AS.format(
            format_name=format_name
        )
    return VISUALIZATION_PROVIDER_MESSAGE_EXPORT_PAGES_AS.format(
        page_count=page_count, format_name=format_name
    )


def _prepare_export_filename(
    format_extension: str,
    bid_name: str,
    page_names: list[str],
) -> str:
    clean_bid_name = sanitize_filename(bid_name)
    clean_names = [sanitize_filename(name) for name in page_names]
    if len(clean_names) == 1:
        filename = VISUALIZATION_PROVIDER_LABEL_ONE_PAGE_FILE_NAME.format(
            bid_name=clean_bid_name,
            page_name=clean_names[0],
            extension=format_extension,
        )
    elif len(clean_names) == _PAGE_PAIR_COUNT:
        filename = VISUALIZATION_PROVIDER_LABEL_TWO_PAGES_FILE_NAME.format(
            bid_name=clean_bid_name,
            first_page_name=clean_names[0],
            second_page_name=clean_names[1],
            extension=format_extension,
        )
    else:
        filename = VISUALIZATION_PROVIDER_LABEL_MORE_PAGES_FILE_NAME.format(
            bid_name=clean_bid_name,
            first_page_name=clean_names[0],
            second_page_name=clean_names[1],
            remaining_count=len(clean_names) - 2,
            extension=format_extension,
        )
    if len(filename) <= _MAX_EXPORT_FILENAME_LENGTH:
        return filename
    overflow = len(filename) - _MAX_EXPORT_FILENAME_LENGTH
    max_project_length = len(clean_bid_name) - overflow - 3
    if max_project_length > _MIN_TRUNCATED_PROJECT_LENGTH:
        truncated_project = clean_bid_name[:max_project_length] + "..."
        return filename.replace(clean_bid_name, truncated_project, 1)
    if len(clean_names) == 1:
        suffix = f".{format_extension}"
        max_page_length = _MAX_EXPORT_FILENAME_LENGTH - len(suffix)
        page_name = clean_names[0]
        if len(page_name) > max_page_length:
            page_name = page_name[: max_page_length - 3] + "..."
        return f"{page_name}{suffix}"
    return VISUALIZATION_PROVIDER_LABEL_EXPORT_PAGES.format(
        page_count=len(clean_names), extension=format_extension
    )


class _MeshGeneratorAdapter(IMeshGenerator):
    def __init__(
        self,
        coord_factory: ICoordinateTransformerFactory,
        color_service: IColorService,
        takeoff_service: ITakeoffDomainService,
    ):
        self._coord_factory = coord_factory
        self._color_service = color_service
        self._takeoff_service = takeoff_service

    def generate_meshes(
        self,
        bid_conditions: dict,
        bid_takeoffs: list,
        page_area_selections: dict | None = None,
        display_mode: str = Config.DISPLAY_MODE_SOLID,
        grayscale_enabled: bool = True,
        *,
        inactive_object_color: str,
        page_infos: dict | None = None,
    ):
        coord_system = self._coord_factory.create()
        coordinate_systems_by_page = {}
        for page_uid, page_info in (page_infos or {}).items():
            page_coord_system = self._coord_factory.create()
            scale_factor1 = float(page_info.get("scale_factor1") or 1.0)
            scale_factor2 = float(page_info.get("scale_factor2") or 1.0)
            scale_ratio = scale_factor2 / scale_factor1
            mesh_width = float(page_info.get("width") or 0.0) * scale_ratio
            mesh_height = float(page_info.get("height") or 0.0) * scale_ratio
            if (
                not math.isfinite(mesh_width)
                or not math.isfinite(mesh_height)
                or mesh_width <= 0.0
                or mesh_height <= 0.0
            ):
                continue
            mesh_page_info = dict(page_info)
            mesh_page_info.update(
                {
                    "scale_factor1": 1.0,
                    "scale_factor2": 1.0,
                    "width": mesh_width,
                    "height": mesh_height,
                }
            )
            page_coord_system.update_page_info(mesh_page_info)
            coordinate_systems_by_page[str(page_uid)] = page_coord_system
        meshes, mesh_colors, bounds = process_takeoffs_to_meshes(
            bid_conditions,
            bid_takeoffs,
            coord_system,
            color_service=self._color_service,
            takeoff_service=self._takeoff_service,
            page_area_selections=page_area_selections,
            display_mode=display_mode,
            grayscale_enabled=grayscale_enabled,
            inactive_object_color=inactive_object_color,
            coordinate_systems_by_page=coordinate_systems_by_page,
        )
        return meshes, mesh_colors, bounds


class _HtmlRendererAdapter(IHtmlRenderer):
    def __init__(
        self,
        coord_factory: ICoordinateTransformerFactory,
        color_service: IColorService,
        takeoff_service: ITakeoffDomainService,
    ):
        self._coord_factory = coord_factory
        self._color_service = color_service
        self._takeoff_service = takeoff_service

    def render(
        self,
        bid_conditions: dict[str, Condition],
        bid_takeoffs: list[Takeoff],
        output_path: str,
        title: str = I_HTML_RENDERER_TITLE_3D_VISUALIZATION,
        display_mode_3d: str = Config.DISPLAY_MODE_SOLID,
        display_mode_2d: str = Config.DISPLAY_MODE_SOLID,
        display_modes_synced: bool = True,
        grayscale_enabled: bool = True,
        page_area_selections: dict[str, str | None] | None = None,
        auto_open: bool = False,
        pages: list[PageVisualizationPageDto] | None = None,
        active_page_uid: str = "",
        layers: list[BidLayer] | None = None,
        areas: list[BidArea] | None = None,
        page_image_layer: ScenePageImageLayer | None = None,
        *,
        inactive_object_color: str,
        include_elevation_callouts: bool,
        elevation_callout_settings: ElevationCalloutSettings = (
            DEFAULT_ELEVATION_CALLOUT_SETTINGS
        ),
        elevation_callout_color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR,
        subtitle: str = "",
        show_edges: bool = False,
        show_tower_crane: bool = True,
    ) -> bool:
        coord_system = self._coord_factory.create()
        return bool(
            visualize_with_threejs(
                bid_conditions,
                bid_takeoffs,
                coord_system,
                self._color_service,
                self._takeoff_service,
                title=title,
                output_path=output_path,
                auto_open=auto_open,
                display_mode_3d=display_mode_3d,
                display_mode_2d=display_mode_2d,
                display_modes_synced=display_modes_synced,
                grayscale_enabled=grayscale_enabled,
                inactive_object_color=inactive_object_color,
                page_area_selections=page_area_selections,
                pages=pages,
                active_page_uid=active_page_uid,
                layers=layers,
                areas=areas,
                page_image_layer=page_image_layer,
                include_elevation_callouts=include_elevation_callouts,
                elevation_callout_settings=elevation_callout_settings,
                elevation_callout_color=elevation_callout_color,
                subtitle=subtitle,
                show_edges=show_edges,
                show_tower_crane=show_tower_crane,
            )
        )


class _ExportStrategyAdapter(IExportStrategy):
    def __init__(
        self,
        name: str,
        extension: str,
        exporter_class: type,
        coord_factory: ICoordinateTransformerFactory,
        color_service: IColorService,
        takeoff_service: ITakeoffDomainService,
    ):
        self._name = name
        self._extension = extension
        self._exporter_class = exporter_class
        self._coord_factory = coord_factory
        self._color_service = color_service
        self._takeoff_service = takeoff_service

    @property
    def name(self) -> str:
        return self._name

    @property
    def extension(self) -> str:
        return self._extension

    def get_dialog_title(self, page_count: int) -> str:
        return _export_dialog_title(self._name, page_count)

    def prepare_filename(self, bid_name: str, page_names: list[str]) -> str:
        return _prepare_export_filename(self._extension, bid_name, page_names)

    def prepare_title(self, bid_name: str, page_names: list[str]) -> str | None:
        return None

    def get_export_options(self, config: Config, page_area_selections=None):
        display_mode = (
            config.display_mode_2d
            if self._extension == "dxf"
            else config.display_mode_3d
        )
        export_options = {
            "display_mode": display_mode,
            "grayscale_enabled": config.grayscale_enabled,
            "inactive_object_color": config.inactive_object_color,
        }
        if page_area_selections is not None:
            export_options["page_area_selections"] = page_area_selections
        return export_options

    def execute_export(
        self, bid_conditions: dict, takeoffs: list, output_path: str, **export_options
    ) -> bool:
        coord_system = self._coord_factory.create()
        exporter = self._exporter_class(
            coord_system, self._color_service, self._takeoff_service
        )
        try:
            return exporter.export(
                bid_conditions, takeoffs, output_path, **export_options
            )
        finally:
            del exporter


class _HtmlExportStrategyAdapter(IExportStrategy):
    def __init__(self, html_renderer: IHtmlRenderer):
        self._name = "HTML"
        self._extension = "html"
        self._html_renderer = html_renderer

    @property
    def name(self) -> str:
        return self._name

    @property
    def extension(self) -> str:
        return self._extension

    def get_dialog_title(self, page_count: int) -> str:
        return _export_dialog_title(self._name, page_count)

    def prepare_filename(self, bid_name: str, page_names: list[str]) -> str:
        return _prepare_export_filename(self._extension, bid_name, page_names)

    def get_export_options(self, config: Config, page_area_selections=None):
        export_options = {
            "display_mode_3d": config.display_mode_3d,
            "display_mode_2d": config.display_mode_2d,
            "display_modes_synced": config.display_modes_synced,
            "grayscale_enabled": config.grayscale_enabled,
            "inactive_object_color": config.inactive_object_color,
            "include_elevation_callouts": config.html_elevation_callouts_enabled,
            "elevation_callout_settings": config.elevation_callout_settings(),
            "elevation_callout_color": config.html_elevation_callout_color,
            "show_edges": config.show_edges,
            "show_tower_crane": config.show_tower_crane,
        }
        if page_area_selections is not None:
            export_options["page_area_selections"] = page_area_selections
        return export_options

    def prepare_title(self, bid_name: str, page_names: list[str]) -> str:
        return bid_name.strip()

    def execute_export(
        self, bid_conditions: dict, takeoffs: list, output_path: str, **export_options
    ) -> bool:
        exportable_takeoffs = [
            t
            for t in takeoffs
            if (c_uid := t.condition_uid) in bid_conditions
            and bid_conditions[c_uid].condition_type in _EXPORTABLE_CONDITION_TYPES
        ]
        if not exportable_takeoffs:
            return False
        return self._html_renderer.render(
            bid_conditions,
            exportable_takeoffs,
            output_path,
            title=export_options.get("title", EXPORT_SERVICE_TITLE_3D_VIEW),
            display_mode_3d=export_options["display_mode_3d"],
            display_mode_2d=export_options["display_mode_2d"],
            display_modes_synced=export_options["display_modes_synced"],
            grayscale_enabled=export_options.get("grayscale_enabled", True),
            inactive_object_color=export_options["inactive_object_color"],
            page_area_selections=export_options.get("page_area_selections"),
            auto_open=False,
            pages=export_options.get("pages"),
            active_page_uid=export_options.get("active_page_uid", ""),
            layers=export_options.get("layers"),
            areas=export_options.get("areas"),
            page_image_layer=export_options.get("page_image_layer"),
            include_elevation_callouts=export_options["include_elevation_callouts"],
            elevation_callout_settings=export_options["elevation_callout_settings"],
            elevation_callout_color=export_options["elevation_callout_color"],
            subtitle=export_options.get("subtitle", ""),
            show_edges=bool(export_options.get("show_edges", False)),
            show_tower_crane=bool(export_options.get("show_tower_crane", True)),
        )


class VisualizationProvider(IVisualizationProvider):
    def __init__(self, takeoff_service: ITakeoffDomainService):
        self._coord_factory: ICoordinateTransformerFactory = (
            CoordinateTransformerFactory()
        )
        self._color_service: IColorService = ColorService()
        self._mesh_generator = _MeshGeneratorAdapter(
            self._coord_factory, self._color_service, takeoff_service
        )
        self._html_renderer = _HtmlRendererAdapter(
            self._coord_factory, self._color_service, takeoff_service
        )
        self._strategies: dict[str, IExportStrategy] = {
            "obj": _ExportStrategyAdapter(
                "OBJ",
                "obj",
                OBJExporter,
                self._coord_factory,
                self._color_service,
                takeoff_service,
            ),
            "dxf": _ExportStrategyAdapter(
                "DXF",
                "dxf",
                DXFExporter,
                self._coord_factory,
                self._color_service,
                takeoff_service,
            ),
            "fbx": _ExportStrategyAdapter(
                "FBX",
                "fbx",
                FBXExporter,
                self._coord_factory,
                self._color_service,
                takeoff_service,
            ),
            "html": _HtmlExportStrategyAdapter(self._html_renderer),
        }

    def get_mesh_generator(self) -> IMeshGenerator:
        return self._mesh_generator

    def get_export_strategy(self, format_key: str) -> IExportStrategy | None:
        return self._strategies.get(format_key)

    def get_available_formats(self) -> list[str]:
        return list(self._strategies.keys())

    def convert_meshes_to_geometries(
        self,
        meshes: Sequence[MeshData],
        mesh_colors: dict[str, str | dict[str, object]],
    ) -> list[MeshGeometry]:
        return meshes_to_geometries(meshes, mesh_colors, self._color_service)
