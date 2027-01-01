from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto

ExportProgressCallback = Callable[[int, int, str], None]


class ExportErrorCode(Enum):
    UNKNOWN_FORMAT = auto()
    NO_DATA = auto()
    WORKER_FAILED = auto()
    WRITE_FAILED = auto()
    UNEXPECTED = auto()


@dataclass
class ExportRequestDto:
    page_uids: list[str]
    format_key: str
    filename: str
    active_page_uid: str | None = None


@dataclass
class ExportResultDto:
    success: bool
    page_count: int = 0
    format_name: str = ""
    error_message: str | None = None
    error_code: ExportErrorCode | None = None
    elevation_name_collisions: tuple[tuple[str, int], ...] = ()
    warnings: tuple[str, ...] = ()
    left_out_overlays: tuple[str, ...] = ()
    pages_without_drawing: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.success
