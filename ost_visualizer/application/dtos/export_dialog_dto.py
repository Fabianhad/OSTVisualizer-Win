from dataclasses import dataclass, field

from ...domain.entities.takeoff import Takeoff
from .export_dto import ExportErrorCode


@dataclass
class ExportDialogDto:
    success: bool
    format_name: str = ""
    error: str = ""
    error_code: ExportErrorCode | None = None
    dialog_title: str = ""
    default_filename: str = ""
    extension: str = ""
    valid_pages: list[str] = field(default_factory=list)
    takeoffs: list[Takeoff] = field(default_factory=list)
    page_names: list[str] = field(default_factory=list)
    bid_name: str = ""
