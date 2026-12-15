from dataclasses import dataclass
from typing import Protocol

from ...domain.entities.annotation import BidAnnotation
from ...domain.entities.config import Config
from ...domain.entities.elevation_callout import (
    DEFAULT_ELEVATION_CALLOUT_SETTINGS,
    ElevationCalloutSettings,
)
from ..dtos.annotation_caption_dto import AnnotationCaptionSettingsDto
from ..dtos.export_dto import ExportProgressCallback, ExportResultDto
from ..dtos.page_export_data_dto import PageExportData


@dataclass(frozen=True)
class PdfElevationCallouts:
    enabled: bool
    settings: ElevationCalloutSettings = DEFAULT_ELEVATION_CALLOUT_SETTINGS
    color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR


class IPDFExporter(Protocol):
    def export(
        self,
        pages_data: list[PageExportData],
        output_path: str,
        display_mode: str,
        grayscale_enabled: bool,
        caption_settings: AnnotationCaptionSettingsDto,
        elevation_callouts: PdfElevationCallouts,
        *,
        inactive_object_color: str,
        page_area_selections: dict[str, str | None] | None = None,
        bid_annotations: list[BidAnnotation] | None = None,
        on_progress: ExportProgressCallback | None = None,
    ) -> ExportResultDto: ...
