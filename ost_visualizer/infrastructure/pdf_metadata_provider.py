import importlib
import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from ..application.dtos.pdf_metadata_dtos import (
    PDF_STATUS_MISSING,
    PDF_STATUS_PAGE_NOT_FOUND,
    PdfPageInfoDto,
    PdfTextRunDto,
    PdfVectorSegmentDto,
)
from ..domain.utils.path_probe import PathProbeState, probe_path

_FileSignature = tuple[int, int] | None
_MetadataCacheKey = tuple[str, _FileSignature, int]


class _PdfNotReadableNowError(Exception):
    """Raised when a PDF exists but cannot be read right now."""


class NativePdfMetadataProvider:
    MAX_CACHE_ENTRIES = 512

    def __init__(
        self,
        logger: logging.Logger | None = None,
        renderer_factory: Callable | None = None,
        geometry_reader_factory: Callable | None = None,
    ) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._renderer_factory = renderer_factory or self._load_renderer_factory()
        self._geometry_reader_factory = (
            geometry_reader_factory or self._load_geometry_reader_factory()
        )
        self._lock = threading.Lock()
        self._page_info_cache: OrderedDict[_MetadataCacheKey, PdfPageInfoDto] = (
            OrderedDict()
        )
        self._text_runs_cache: OrderedDict[_MetadataCacheKey, list[PdfTextRunDto]] = (
            OrderedDict()
        )
        self._segments_cache: OrderedDict[
            _MetadataCacheKey, list[PdfVectorSegmentDto]
        ] = OrderedDict()

    @staticmethod
    def _load_renderer_factory() -> Callable:
        module = importlib.import_module(
            "ost_visualizer.presentation.visualization.pdf.ost_pdf"
        )
        return module.PDFRenderer

    @staticmethod
    def _load_geometry_reader_factory() -> Callable:
        module = importlib.import_module(
            "ost_visualizer.presentation.visualization.exporters.ost_pdf_writer"
        )
        return module.PDFWriter

    def _visible_origin(
        self, file_path: str, page_index: int
    ) -> tuple[float, float] | None:
        try:
            geometries = self._geometry_reader_factory().get_page_geometries(file_path)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._logger.warning(
                "Failed to read PDF page geometry: %s", type(exc).__name__
            )
            return None
        if not 0 <= page_index < len(geometries):
            return 0.0, 0.0
        min_x, min_y = geometries[page_index].visible_box[:2]
        return float(min_x), float(min_y)

    @staticmethod
    def _file_signature(file_path: str) -> _FileSignature:
        try:
            stat = os.stat(file_path)
        except OSError:
            return None
        return int(stat.st_mtime_ns), int(stat.st_size)

    def _cache_key(self, file_path: str, page_index: int) -> _MetadataCacheKey:
        clean_path = str(file_path or "")
        clean_page_index = int(page_index or 0)
        return (
            clean_path,
            self._file_signature(clean_path),
            clean_page_index,
        )

    def _store_lru(self, cache: OrderedDict, key, value) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self.MAX_CACHE_ENTRIES:
            cache.popitem(last=False)

    def _keep(self, cache: OrderedDict, key: _MetadataCacheKey, value) -> None:
        _clean_path, file_signature, _clean_page_index = key
        if file_signature is None:
            return
        with self._lock:
            self._store_lru(cache, key, value)

    def get_page_info(self, file_path: str, page_index: int) -> PdfPageInfoDto:
        key = self._cache_key(file_path, page_index)
        clean_path, _file_signature, clean_page_index = key
        with self._lock:
            cached = self._page_info_cache.get(key)
            if cached is not None:
                self._page_info_cache.move_to_end(key)
                return cached
        try:
            info = self._read_page_info(clean_path, clean_page_index)
        except _PdfNotReadableNowError:
            return PdfPageInfoDto(status="unavailable")
        self._keep(self._page_info_cache, key, info)
        return info

    def get_text_runs(self, file_path: str, page_index: int) -> list[PdfTextRunDto]:
        key = self._cache_key(file_path, page_index)
        clean_path, _file_signature, clean_page_index = key
        with self._lock:
            cached = self._text_runs_cache.get(key)
            if cached is not None:
                self._text_runs_cache.move_to_end(key)
                return list(cached)
        try:
            runs, origin_known = self._read_text_runs(clean_path, clean_page_index)
        except _PdfNotReadableNowError:
            return []
        if origin_known:
            self._keep(self._text_runs_cache, key, list(runs))
        return list(runs)

    def get_vector_segments(
        self, file_path: str, page_index: int
    ) -> list[PdfVectorSegmentDto]:
        key = self._cache_key(file_path, page_index)
        clean_path, _file_signature, clean_page_index = key
        with self._lock:
            cached = self._segments_cache.get(key)
            if cached is not None:
                self._segments_cache.move_to_end(key)
                return list(cached)
        try:
            segments, origin_known = self._read_vector_segments(
                clean_path, clean_page_index
            )
        except _PdfNotReadableNowError:
            return []
        if origin_known:
            self._keep(self._segments_cache, key, list(segments))
        return list(segments)

    def _is_file(self, path: Path) -> bool:
        probe = probe_path(path, quiet=True)
        if probe.state is PathProbeState.INACCESSIBLE:
            self._logger.warning("Failed to look up PDF file: %s", probe.reason)
            raise _PdfNotReadableNowError
        return probe.is_file

    @staticmethod
    def _require_readable(path: Path) -> None:
        try:
            with path.open("rb") as handle:
                handle.read(1)
        except OSError as exc:
            raise _PdfNotReadableNowError from exc

    def _read_page_info(self, file_path: str, page_index: int) -> PdfPageInfoDto:
        path = Path(file_path)
        if not file_path:
            return PdfPageInfoDto(status="not_configured")
        if path.suffix.lower() != ".pdf":
            return PdfPageInfoDto(status="not_pdf")
        if not self._is_file(path):
            return PdfPageInfoDto(status=PDF_STATUS_MISSING)
        renderer = self._renderer_factory()
        opened = False
        try:
            opened = bool(renderer.open(file_path))
            if not opened:
                self._require_readable(path)
                return PdfPageInfoDto(status="unavailable")
            page_count = int(renderer.page_count())
            if not self._page_exists(page_index, page_count):
                return PdfPageInfoDto(
                    status=PDF_STATUS_PAGE_NOT_FOUND, page_count=page_count
                )
            native_info = renderer.page_info(page_index)
            if native_info is None:
                self._require_readable(path)
                return PdfPageInfoDto(status="unavailable", page_count=page_count)
            return PdfPageInfoDto(
                status="ok",
                page_count=page_count,
                effective_width_pts=float(native_info.effective_width_pts),
                effective_height_pts=float(native_info.effective_height_pts),
                media_width_pts=float(native_info.media_width_pts),
                media_height_pts=float(native_info.media_height_pts),
                crop_width_pts=float(native_info.crop_width_pts),
                crop_height_pts=float(native_info.crop_height_pts),
                intrinsic_rotation=int(native_info.intrinsic_rotation),
            )
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
            self._logger.warning("Failed to read PDF page info: %s", type(exc).__name__)
            self._require_readable(path)
            return PdfPageInfoDto(status="unavailable")
        finally:
            if opened:
                renderer.close()

    def _read_text_runs(
        self, file_path: str, page_index: int
    ) -> tuple[list[PdfTextRunDto], bool]:
        path = Path(file_path)
        if not file_path or path.suffix.lower() != ".pdf":
            return [], True
        if not self._is_file(path):
            return [], True
        renderer = self._renderer_factory()
        opened = False
        try:
            opened = bool(renderer.open(file_path))
            if not opened:
                self._require_readable(path)
                return [], True
            if not self._page_exists(page_index, int(renderer.page_count())):
                return [], True
            origin = self._visible_origin(file_path, page_index)
            origin_x, origin_y = origin or (0.0, 0.0)
            runs: list[PdfTextRunDto] = []
            for native_run in renderer.extract_text_runs(page_index):
                try:
                    runs.append(
                        PdfTextRunDto(
                            text=str(native_run.text or ""),
                            left=float(native_run.left) - origin_x,
                            top=float(native_run.top) - origin_y,
                            right=float(native_run.right) - origin_x,
                            bottom=float(native_run.bottom) - origin_y,
                        )
                    )
                except (AttributeError, TypeError, ValueError):
                    continue
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
            self._logger.warning("Failed to read PDF text runs: %s", type(exc).__name__)
            self._require_readable(path)
            return [], True
        else:
            return runs, origin is not None
        finally:
            if opened:
                renderer.close()

    def _read_vector_segments(
        self, file_path: str, page_index: int
    ) -> tuple[list[PdfVectorSegmentDto], bool]:
        path = Path(file_path)
        if not file_path or path.suffix.lower() != ".pdf":
            return [], True
        if not self._is_file(path):
            return [], True
        renderer = self._renderer_factory()
        opened = False
        try:
            opened = bool(renderer.open(file_path))
            if not opened:
                self._require_readable(path)
                return [], True
            if not self._page_exists(page_index, int(renderer.page_count())):
                return [], True
            origin = self._visible_origin(file_path, page_index)
            origin_x, origin_y = origin or (0.0, 0.0)
            segments: list[PdfVectorSegmentDto] = []
            for x1, y1, x2, y2 in renderer.extract_path_segments(page_index):
                segments.append(
                    PdfVectorSegmentDto(
                        x1=float(x1) - origin_x,
                        y1=float(y1) - origin_y,
                        x2=float(x2) - origin_x,
                        y2=float(y2) - origin_y,
                    )
                )
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
            self._logger.warning(
                "Failed to read PDF vector segments: %s", type(exc).__name__
            )
            self._require_readable(path)
            return [], True
        else:
            return segments, origin is not None
        finally:
            if opened:
                renderer.close()

    @staticmethod
    def _page_exists(page_index: int, page_count: int) -> bool:
        return 0 <= page_index < page_count
