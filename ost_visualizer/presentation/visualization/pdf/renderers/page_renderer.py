import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader

from .....application.render_quality import RASTER_NATIVE_RENDER_SCALE
from .....domain.entities.file_extensions import TIFF_EXTENSIONS, is_pdf_suffix
from .....domain.utils.path_probe import PathProbeState, probe_path
from ...utils.image_bands import convert_to_format
from ...utils.source_signature import SourceFileSignature, source_file_signature
from .. import ost_pdf
from ..pdfium_lock import pdfium_lock

logger = logging.getLogger(__name__)


class PageRenderer:
    IMAGE_EXTENSIONS = TIFF_EXTENSIONS
    _pdfium_lock = pdfium_lock

    def __init__(self):
        self._pdf_renderer = None
        self._current_pdf_path: str | None = None
        self._current_pdf_signature: SourceFileSignature = None

    @staticmethod
    def _file_signature(file_path: str) -> SourceFileSignature:
        return source_file_signature(file_path)

    @staticmethod
    def _source_exists(file_path: str, missing_warning: str = "") -> bool:
        probe = probe_path(file_path)
        if probe.exists:
            return True
        if missing_warning and probe.state is PathProbeState.MISSING:
            logger.warning(missing_warning, file_path)
        return False

    def _ensure_pdf_open_locked(self, file_path: str):
        renderer = self._get_pdf_renderer()
        if not renderer:
            logger.error("PDF rendering not available")
            return None
        file_signature = self._file_signature(file_path)
        if (
            self._current_pdf_path == file_path
            and self._current_pdf_signature == file_signature
        ):
            return renderer
        renderer.close()
        self._current_pdf_path = None
        self._current_pdf_signature = None
        if not renderer.open(file_path):
            probe = probe_path(file_path)
            pdfium_error = renderer.get_last_error()
            if probe.state is PathProbeState.MISSING:
                logger.error("Failed to open PDF (file not found): %s", file_path)
            elif probe.state is PathProbeState.INACCESSIBLE:
                logger.error("Failed to open PDF (%s): %s", probe.reason, file_path)
            elif not probe.is_file:
                logger.error("Failed to open PDF (not a file): %s", file_path)
            else:
                logger.error(
                    "Failed to open PDF (%s, size=%s): %s",
                    pdfium_error,
                    probe.size,
                    file_path,
                )
            return None
        self._current_pdf_path = file_path
        self._current_pdf_signature = file_signature
        return renderer

    def _get_pdf_renderer(self):
        if self._pdf_renderer is None:
            self._pdf_renderer = ost_pdf.PDFRenderer()
        return self._pdf_renderer

    def render(
        self,
        file_path: str,
        page_index: int,
        scale: float,
        rotation: int,
        native_cancel_token=None,
    ) -> QImage | None:
        if not file_path:
            return None
        path = Path(file_path)
        if not self._source_exists(file_path, "File not found: %s"):
            return None
        ext = path.suffix.lower()
        if is_pdf_suffix(ext):
            return self._render_pdf(
                file_path,
                page_index,
                scale,
                rotation,
                native_cancel_token,
            )
        if ext in self.IMAGE_EXTENSIONS:
            return self._render_image(file_path, scale)
        logger.warning("Unsupported file type: %s", ext)
        return None

    def _render_pdf(
        self,
        file_path: str,
        page_index: int,
        scale: float,
        rotation: int,
        native_cancel_token=None,
    ) -> QImage | None:
        with self._pdfium_lock:
            renderer = self._ensure_pdf_open_locked(file_path)
            if not renderer:
                return None
            page_count = renderer.page_count()
            if page_index < 0 or page_index >= page_count:
                page_index = max(0, min(page_index, page_count - 1))
            if native_cancel_token is None:
                result = renderer.render_page(page_index, scale, rotation)
            else:
                result = renderer.render_page_cancellable(
                    page_index,
                    scale,
                    rotation,
                    native_cancel_token,
                )
            render_error = "" if result else renderer.get_last_error()
        if not result:
            if native_cancel_token is not None and native_cancel_token.is_cancelled():
                return None
            logger.error("Failed to render PDF page %s: %s", page_index, render_error)
            return None
        data = result.to_bytes()
        qimage = QImage(
            data,
            result.width,
            result.height,
            result.stride,
            QImage.Format.Format_ARGB32,
        )
        return convert_to_format(qimage, QImage.Format.Format_ARGB32_Premultiplied)

    def _render_image(
        self,
        file_path: str,
        scale: float,
    ) -> QImage | None:
        QImageReader.setAllocationLimit(0)
        reader = QImageReader(file_path)
        image = reader.read()
        if image.isNull():
            logger.error(
                "Failed to load image: %s - %s", file_path, reader.errorString()
            )
            return None
        if scale != RASTER_NATIVE_RENDER_SCALE:
            new_width = int(image.width() * scale)
            new_height = int(image.height() * scale)
            image = image.scaled(
                new_width,
                new_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return image

    def render_frame(
        self,
        file_path: str,
        page_index: int,
        scale: float,
        frame_x_pts: float,
        frame_y_pts: float,
        frame_w_pts: float,
        frame_h_pts: float,
        rotation: int,
        native_cancel_token=None,
    ) -> QImage | None:
        if not file_path:
            return None
        path = Path(file_path)
        if not self._source_exists(file_path) or not is_pdf_suffix(path.suffix):
            return None
        with self._pdfium_lock:
            renderer = self._ensure_pdf_open_locked(file_path)
            if not renderer:
                return None
            if native_cancel_token is None:
                result = renderer.render_page_frame(
                    page_index,
                    scale,
                    frame_x_pts,
                    frame_y_pts,
                    frame_w_pts,
                    frame_h_pts,
                    rotation,
                )
            else:
                result = renderer.render_page_frame_cancellable(
                    page_index,
                    scale,
                    frame_x_pts,
                    frame_y_pts,
                    frame_w_pts,
                    frame_h_pts,
                    rotation,
                    native_cancel_token,
                )
        if not result:
            return None
        data = result.to_bytes()
        qimage = QImage(
            data,
            result.width,
            result.height,
            result.stride,
            QImage.Format.Format_ARGB32,
        )
        return convert_to_format(qimage, QImage.Format.Format_ARGB32_Premultiplied)

    def get_page_count(self, file_path: str) -> int | None:
        if not self._source_exists(file_path):
            return None
        if not is_pdf_suffix(Path(file_path).suffix):
            return 1
        with self._pdfium_lock:
            renderer = self._ensure_pdf_open_locked(file_path)
            if not renderer:
                return None
            return renderer.page_count()

    def get_page_size(self, file_path: str, page_index: int = 0) -> tuple:
        path = Path(file_path)
        if not self._source_exists(file_path, "get_page_size: File not found: %s"):
            return (0.0, 0.0)
        if is_pdf_suffix(path.suffix):
            with self._pdfium_lock:
                renderer = self._ensure_pdf_open_locked(file_path)
                if not renderer:
                    return (0.0, 0.0)
                return renderer.page_size(page_index)
        else:
            reader = QImageReader(file_path)
            size = reader.size()
            if size.isValid():
                return (float(size.width()), float(size.height()))
            return (0.0, 0.0)

    def get_page_info(self, file_path: str, page_index: int = 0) -> dict:
        info = {
            "pdf_width": 0.0,
            "pdf_height": 0.0,
            "media_width_pts": 0.0,
            "media_height_pts": 0.0,
            "crop_width_pts": 0.0,
            "crop_height_pts": 0.0,
            "intrinsic_rotation": 0,
        }
        path = Path(file_path)
        if not self._source_exists(file_path):
            return info
        if is_pdf_suffix(path.suffix):
            with self._pdfium_lock:
                renderer = self._ensure_pdf_open_locked(file_path)
                if not renderer:
                    return info
                page_info = renderer.page_info(page_index)
            if not page_info:
                return info
            info["pdf_width"] = page_info.effective_width_pts
            info["pdf_height"] = page_info.effective_height_pts
            info["media_width_pts"] = page_info.media_width_pts
            info["media_height_pts"] = page_info.media_height_pts
            info["crop_width_pts"] = page_info.crop_width_pts
            info["crop_height_pts"] = page_info.crop_height_pts
            info["intrinsic_rotation"] = page_info.intrinsic_rotation
        else:
            width, height = self.get_page_size(file_path, page_index)
            info["pdf_width"] = width
            info["pdf_height"] = height
        return info

    def extract_text_runs(self, file_path: str, page_index: int = 0) -> list:
        path = Path(file_path)
        if not self._source_exists(file_path) or not is_pdf_suffix(path.suffix):
            return []
        with self._pdfium_lock:
            renderer = self._ensure_pdf_open_locked(file_path)
            if not renderer:
                return []
            return list(renderer.extract_text_runs(page_index))

    def close(self):
        with self._pdfium_lock:
            if self._pdf_renderer:
                self._pdf_renderer.close()
                self._pdf_renderer = None
            self._current_pdf_path = None
            self._current_pdf_signature = None
