import base64
import contextlib
import html
import json
import os
import re
import tempfile
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .....application.dtos.page_visualization_page_dto import PageVisualizationPageDto
from .....application.dtos.scene_data_dto import SceneData, ScenePageImageLayer
from .....application.interfaces.i_color_service import IColorService
from .....application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from .....application.interfaces.i_takeoff_domain_service import ITakeoffDomainService
from .....domain.entities.area import BidArea
from .....domain.entities.condition import Condition
from .....domain.entities.config import Config
from .....domain.entities.elevation_callout import (
    DEFAULT_ELEVATION_CALLOUT_SETTINGS,
    ElevationCalloutSettings,
)
from .....domain.entities.layer import BidLayer
from .....domain.entities.takeoff import Takeoff
from .....domain.services.page_image_plane_transform import (
    resolve_page_floor_elevations,
    threejs_page_plane_transform,
)
from ....texts import THREEJS_RENDERER_TITLE_OST_TAKEOFF_3D_VISUALIZATION
from ....utils.theme import current_theme_scheme
from ...exporters import ost_pdf_writer
from ...pdf import ost_pdf
from ...pdf.pdfium_lock import pdfium_lock
from ...utils.replaced_files import files_replaced_on_success
from .adapters.threejs_mesh_adapter import ThreejsMeshAdapter
from .mesh_processor import process_meshes_for_threejs
from .tower_crane_scene import build_tower_crane_scene_data
from .two_d_takeoff_processor import process_takeoffs_2d_for_threejs


@dataclass(frozen=True, kw_only=True)
class ThreejsSceneOptions:
    inactive_object_color: str
    include_elevation_callouts: bool
    title: str = THREEJS_RENDERER_TITLE_OST_TAKEOFF_3D_VISUALIZATION
    output_path: str | None = None
    auto_open: bool = True
    display_mode_3d: str = Config.DISPLAY_MODE_SOLID
    display_mode_2d: str = Config.DISPLAY_MODE_SOLID
    display_modes_synced: bool = True
    grayscale_enabled: bool = True
    page_area_selections: dict | None = None
    pages: list[PageVisualizationPageDto] | None = None
    active_page_uid: str = ""
    layers: list[BidLayer] | None = None
    areas: list[BidArea] | None = None
    page_image_layer: ScenePageImageLayer | None = None
    elevation_callout_settings: ElevationCalloutSettings = (
        DEFAULT_ELEVATION_CALLOUT_SETTINGS
    )
    elevation_callout_color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR
    subtitle: str = ""
    show_edges: bool = False
    show_tower_crane: bool = True
    on_page_without_drawing: Callable[[str], None] | None = None


@dataclass(frozen=True, kw_only=True)
class PageTakeoffStyle:
    inactive_object_color: str
    include_elevation_callouts: bool
    elevation_callout_settings: ElevationCalloutSettings = (
        DEFAULT_ELEVATION_CALLOUT_SETTINGS
    )
    elevation_callout_color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR


def visualize_with_threejs(
    bid_conditions: dict[str, Condition],
    bid_takeoffs: list[Takeoff],
    coord_system: ICoordinateTransformer,
    color_service: IColorService,
    takeoff_service: ITakeoffDomainService,
    options: ThreejsSceneOptions,
) -> str | None:
    if not bid_conditions or not bid_takeoffs:
        return None
    processed_meshes, bounds = process_meshes_for_threejs(
        bid_conditions,
        bid_takeoffs,
        coord_system,
        color_service=color_service,
        takeoff_service=takeoff_service,
        display_mode=options.display_mode_3d,
        grayscale_enabled=options.grayscale_enabled,
        inactive_object_color=options.inactive_object_color,
        page_area_selections=options.page_area_selections,
        areas=options.areas,
    )
    if not processed_meshes:
        return None
    adapter = ThreejsMeshAdapter(color_service)
    scene_data = adapter.build_scene_data(
        processed_meshes,
        bounds,
        options.title,
        layers=options.layers,
        areas=options.areas,
        page_image_layer=options.page_image_layer,
    )
    scene_data["display_modes"] = {
        "synced": bool(options.display_modes_synced),
        "mode_3d": options.display_mode_3d,
        "mode_2d": options.display_mode_2d,
    }
    scene_data["subtitle"] = options.subtitle
    scene_data["view_options"] = {
        "edges": bool(options.show_edges),
        "tower_crane": bool(options.show_tower_crane),
    }
    tower_cranes = build_tower_crane_scene_data(processed_meshes)
    if tower_cranes is not None:
        scene_data["tower_cranes"] = tower_cranes
    page_entries, pdf_documents, takeoffs_2d, elevation_callouts = (
        _build_multi_page_data(
            options.pages or [],
            bid_conditions,
            bid_takeoffs,
            color_service,
            takeoff_service,
            options.display_mode_2d,
            options.grayscale_enabled,
            options.page_area_selections,
            page_floor_elevations=resolve_page_floor_elevations(
                (
                    str(metadata.get("page_uid", "") or ""),
                    (vertex[2] for vertex in mesh.vertices),
                )
                for mesh, metadata in processed_meshes
            ),
            style=PageTakeoffStyle(
                inactive_object_color=options.inactive_object_color,
                include_elevation_callouts=options.include_elevation_callouts,
                elevation_callout_settings=options.elevation_callout_settings,
                elevation_callout_color=options.elevation_callout_color,
            ),
        )
    )
    if page_entries:
        exported_page_uids = [page["uid"] for page in page_entries]
        scene_data["pages"] = page_entries
        scene_data["selected_page_uids"] = exported_page_uids
        scene_data["active_page_uid"] = (
            options.active_page_uid
            if options.active_page_uid in exported_page_uids
            else exported_page_uids[0]
        )
        if options.on_page_without_drawing is not None:
            for page in page_entries:
                if not page["pdf_document_uid"]:
                    options.on_page_without_drawing(page["uid"])
        scene_data["takeoffs_2d"] = takeoffs_2d
        if elevation_callouts:
            scene_data["elevation_callouts"] = elevation_callouts
        if pdf_documents:
            scene_data["pdf_documents"] = pdf_documents
    html_content = _generate_html(scene_data, options.title, options.subtitle)
    output_path = options.output_path
    if output_path is None:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".html") as temp_file:
            output_path = temp_file.name
    with files_replaced_on_success(output_path) as (written_path,):
        Path(written_path).write_text(html_content, encoding="utf-8")
    if options.auto_open:
        webbrowser.open(Path(output_path).resolve().as_uri())
    return output_path


def _build_multi_page_data(
    pages: list[PageVisualizationPageDto],
    bid_conditions: dict[str, Condition],
    bid_takeoffs: list[Takeoff],
    color_service: IColorService,
    takeoff_service: ITakeoffDomainService,
    display_mode: str,
    grayscale_enabled: bool,
    page_area_selections: dict | None,
    *,
    page_floor_elevations: dict[str, float],
    style: PageTakeoffStyle,
):
    page_entries = []
    takeoffs_2d = []
    elevation_callouts = []
    pdf_documents_by_source_page: dict[tuple[str, int], str] = {}
    pdf_documents = []
    pages_that_open: dict[str, frozenset[int]] = {}
    page_indexes = {int(page["pdf_page_index"] or 0) for page in pages}
    takeoffs_by_page: dict[str, list[Takeoff]] = {}
    for takeoff in bid_takeoffs:
        takeoffs_by_page.setdefault(takeoff.page_uid or "", []).append(takeoff)
    for page in pages:
        page_uid = str(page["uid"])
        pdf_document_uid = ""
        pdf_path = page.get("pdf_path")
        pdf_page_index = int(page["pdf_page_index"] or 0)
        if pdf_path and os.path.isfile(pdf_path):
            normalized_pdf_path = os.path.abspath(pdf_path)
            source_page_key = (normalized_pdf_path, pdf_page_index)
            pdf_document_uid = pdf_documents_by_source_page.get(source_page_key, "")
            if normalized_pdf_path not in pages_that_open:
                pages_that_open[normalized_pdf_path] = _pdf_pages_that_open(
                    normalized_pdf_path, page_indexes
                )
            if (
                not pdf_document_uid
                and pdf_page_index in pages_that_open[normalized_pdf_path]
            ):
                data_base64 = _extract_pdf_page_base64(
                    normalized_pdf_path, pdf_page_index
                )
                if data_base64:
                    pdf_document_uid = f"pdf-{len(pdf_documents) + 1}"
                    pdf_documents_by_source_page[source_page_key] = pdf_document_uid
                    pdf_documents.append(
                        {"uid": pdf_document_uid, "data_base64": data_base64}
                    )
        page_entry = {
            "uid": page_uid,
            "label": str(page["label"] or page_uid),
            "name": str(page["name"] or ""),
            "sheet_no": str(page["sheet_no"] or ""),
            "sequence": int(page["sequence"] or 0),
            "width": float(page["width"] or 0.0),
            "height": float(page["height"] or 0.0),
            "page_width": float(page["page_width"] or 0.0),
            "page_height": float(page["page_height"] or 0.0),
            "image_layer_uid": str(page["image_layer_uid"] or ""),
            "visible": True,
            "pdf_document_uid": pdf_document_uid,
            "pdf_page_index": pdf_page_index,
        }
        transform = None
        if page_uid in page_floor_elevations:
            transform = threejs_page_plane_transform(
                float(page["page_width"] or 0.0),
                float(page["page_height"] or 0.0),
                page_floor_elevations[page_uid],
            )
        if transform is not None:
            page_entry.update(
                {
                    "plane_x": transform.plane_x,
                    "plane_y": transform.plane_y,
                    "plane_z": transform.plane_z,
                    "plane_width": transform.plane_width,
                    "plane_height": transform.plane_height,
                    "plane_flip_u": transform.flip_u,
                    "plane_flip_v": transform.flip_v,
                }
            )
        page_entries.append(page_entry)
        if page["width"] > 0 and page["height"] > 0:
            page_info = {
                "scale_factor1": 1.0,
                "scale_factor2": page["scale_ratio"] or 1.0,
                "rotation": page["rotation"],
                "flip_x": page["flip_x"],
                "flip_y": page["flip_y"],
                "width": page["width"],
                "height": page["height"],
                "view_scale": 1.0,
            }
            page_takeoffs_2d, page_elevation_callouts = process_takeoffs_2d_for_threejs(
                bid_conditions,
                takeoffs_by_page.get(page_uid, []),
                color_service,
                takeoff_service,
                page_info,
                include_elevation_callouts=style.include_elevation_callouts,
                display_mode=display_mode,
                grayscale_enabled=grayscale_enabled,
                inactive_object_color=style.inactive_object_color,
                page_area_selections=page_area_selections,
                elevation_callout_settings=style.elevation_callout_settings,
                elevation_callout_color=style.elevation_callout_color,
            )
            takeoffs_2d.extend(page_takeoffs_2d)
            elevation_callouts.extend(page_elevation_callouts)
    return page_entries, pdf_documents, takeoffs_2d, elevation_callouts


def _pdf_pages_that_open(pdf_path: str, page_indexes: set[int]) -> frozenset[int]:
    with pdfium_lock:
        renderer = ost_pdf.PDFRenderer()
        try:
            if not renderer.open(pdf_path):
                return frozenset()
            page_count = renderer.page_count()
            pages = frozenset(
                page_index
                for page_index in page_indexes
                if min(renderer.page_size(page_index)) > 0
            )
        finally:
            renderer.close()
    if not _extract_pdf_page_base64(
        pdf_path, page_count - 1
    ) or _extract_pdf_page_base64(pdf_path, page_count):
        return frozenset()
    return pages


def _extract_pdf_page_base64(pdf_path: str, page_index: int) -> str:
    output_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_pdf:
            output_path = temp_pdf.name
        writer = ost_pdf_writer.PDFWriter()
        if not writer.copy_page(pdf_path, page_index, output_path):
            return ""
        with open(output_path, "rb") as extracted_pdf:
            return base64.b64encode(extracted_pdf.read()).decode("ascii")
    except OSError:
        return ""
    finally:
        if output_path:
            with contextlib.suppress(OSError):
                os.unlink(output_path)


def _export_theme() -> str:
    scheme = current_theme_scheme()
    return "" if scheme == Config.THEME_SYSTEM else scheme


def _generate_html(scene_data: SceneData, title: str, subtitle: str = "") -> str:
    template_path = Path(__file__).parent / "templates" / "viewer.html"
    with open(template_path, encoding="utf-8") as f:
        template = f.read()
    scene_json = json.dumps(scene_data, separators=(",", ":")).replace("<", "\\u003c")
    replacements = {
        "{{TITLE}}": html.escape(title, quote=False),
        "{{SUBTITLE}}": html.escape(subtitle, quote=False),
        "{{SCENE_DATA}}": scene_json,
        "{{APP_THEME}}": json.dumps(_export_theme()),
    }
    return re.sub(
        r"\{\{(?:TITLE|SUBTITLE|SCENE_DATA|APP_THEME)\}\}",
        lambda match: replacements[match.group(0)],
        template,
    )
