import contextlib
import hashlib
import logging
import os
import tempfile
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PureWindowsPath

from ....application.dtos.export_dto import (
    ExportErrorCode,
    ExportProgressCallback,
    ExportResultDto,
)
from ....application.interfaces.i_ost_exporter import IOstExporter
from ....application.interfaces.i_uom_service import IUOMService
from ....domain.dtos.raw_bid_data_dto import RawBidData
from ....domain.entities.file_extensions import OSP_IMAGE_EXTENSIONS
from ....domain.services.file_error_reasons import describe_write_failure
from ....shared.texts import (
    EXPORT_SERVICE_LABEL_BID,
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
)
from ...texts import (
    OSP_EXPORTER_LABEL_COLLECTING,
    OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING,
    OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING_AND_MORE,
    OSP_EXPORTER_STATUS_BUILDING_OST,
    OSP_EXPORTER_STATUS_COLLECTING_IMAGES,
    OSP_EXPORTER_STATUS_PACKAGING_ARCHIVE,
    OSP_EXPORTER_STATUS_WRITING_METADATA,
)
from . import ost_cab

logger = logging.getLogger(__name__)
_DEFAULT_BID_NAME = EXPORT_SERVICE_LABEL_BID
_IMAGE_PATH_ATTRS = ("ImagePath", "OverlayImagePath")
_INVALID_PATH_CHARS = set('/\\:*?"<>|')
_PACKAGE_IMAGE_ROOT = "TempImages!.tmp"


@dataclass(frozen=True)
class _PackageImageReference:
    page_row: dict[str, str]
    attribute_name: str
    canonical_source_path: str
    source_path: str
    filename: str
    page_uid: str


class OspExporter:
    def __init__(
        self,
        uom_service: IUOMService,
        version: str,
        ost_exporter_factory: Callable[[IUOMService], IOstExporter],
    ):
        self._uom_service = uom_service
        self._version = version
        self._ost_exporter_factory = ost_exporter_factory

    def export(
        self,
        raw_data: RawBidData,
        output_file: str,
        bid_name: str = EXPORT_SERVICE_LABEL_BID,
        on_progress: ExportProgressCallback | None = None,
    ) -> ExportResultDto:
        def _report(current: int, total: int, description: str) -> None:
            if on_progress:
                on_progress(current, total, description)

        try:
            _report(1, 4, OSP_EXPORTER_STATUS_BUILDING_OST)
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                source_files: list[str] = []
                archive_names: list[str] = []
                package_data, image_sources, missing_images = (
                    self._prepare_package_data(raw_data)
                )
                if missing_images:
                    preview = "; ".join(missing_images[:10])
                    more_count = len(missing_images) - 10
                    return ExportResultDto(
                        success=False,
                        format_name="OSP",
                        error_message=(
                            OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING_AND_MORE.format(
                                preview=preview, more_count=more_count
                            )
                            if more_count > 0
                            else OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING.format(
                                preview=preview
                            )
                        ),
                        error_code=ExportErrorCode.WRITE_FAILED,
                    )
                ost_name = (
                    self._safe_path_component(
                        bid_name or _DEFAULT_BID_NAME,
                        default=_DEFAULT_BID_NAME,
                    )
                    + ".ost"
                )
                ost_path = tmp_path / ost_name
                ost_exporter = self._ost_exporter_factory(self._uom_service)
                ost_result = ost_exporter.export(package_data, str(ost_path))
                if not ost_result.success:
                    return ExportResultDto(
                        success=False,
                        format_name="OSP",
                        error_message=(
                            ost_result.error_message
                            or EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT
                        ),
                        error_code=ExportErrorCode.WRITE_FAILED,
                    )
                source_files.append(str(ost_path))
                archive_names.append(ost_name)
                _report(2, 4, OSP_EXPORTER_STATUS_WRITING_METADATA)
                bid_trans_path = self._generate_bid_trans_xml(tmp_path)
                source_files.append(str(bid_trans_path))
                archive_names.append("BidTrans.xml")
                _report(3, 4, OSP_EXPORTER_STATUS_COLLECTING_IMAGES)
                self._collect_images(
                    image_sources,
                    source_files,
                    archive_names,
                    _report,
                )
                _report(4, 4, OSP_EXPORTER_STATUS_PACKAGING_ARCHIVE)
                output_path = Path(output_file).resolve()
                temp_fd, temp_output = tempfile.mkstemp(
                    prefix=".osp-",
                    suffix=".tmp",
                    dir=output_path.parent,
                )
                os.close(temp_fd)
                try:
                    if not ost_cab.create_cab_with_names(
                        source_files, archive_names, temp_output
                    ):
                        logger.error("CAB archive creation failed for %s", output_path)
                        return ExportResultDto(
                            success=False,
                            format_name="OSP",
                            error_message=EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                            error_code=ExportErrorCode.WRITE_FAILED,
                        )
                    os.replace(temp_output, output_path)
                    temp_output = ""
                finally:
                    if temp_output:
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(temp_output)
            return ExportResultDto(
                success=True, format_name="OSP", warnings=ost_result.warnings
            )
        except OSError as exc:
            logger.error("OSP export failed: %s", exc, exc_info=True)
            return ExportResultDto(
                success=False,
                format_name="OSP",
                error_message=describe_write_failure(
                    exc,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                ),
                error_code=ExportErrorCode.WRITE_FAILED,
            )
        except Exception as e:
            logger.error("OSP export failed: %s", e, exc_info=True)
            return ExportResultDto(
                success=False,
                format_name="OSP",
                error_message=EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
                error_code=ExportErrorCode.UNEXPECTED,
            )

    def _collect_images(
        self,
        image_sources: dict[str, str],
        source_files: list[str],
        archive_names: list[str],
        report: Callable[[int, int, str], None],
    ) -> None:
        total = max(len(image_sources), 1)
        for index, archive_name in enumerate(sorted(image_sources), start=1):
            source_path = image_sources[archive_name]
            report(
                index,
                total,
                OSP_EXPORTER_LABEL_COLLECTING.format(file_name=Path(source_path).name),
            )
            source_files.append(source_path)
            archive_names.append(archive_name)

    def _prepare_package_data(
        self, raw_data: RawBidData
    ) -> tuple[RawBidData, dict[str, str], list[str]]:
        package_data = self._clone_raw_bid_data(raw_data)
        package_image_sources: dict[str, str] = {}
        package_member_by_source: dict[str, str] = {}
        reserved_member_names: set[str] = set()
        missing_images: list[str] = []
        image_references: list[_PackageImageReference] = []
        filename_by_source: dict[str, str] = {}
        for page_row in package_data.bid_tables.get("BidPages", []):
            page_uid = str(page_row.get("UID", "") or "page")
            for attr in _IMAGE_PATH_ATTRS:
                original_image_path = page_row.get(attr, "") or ""
                if not original_image_path:
                    continue
                source_image_path = Path(original_image_path)
                if source_image_path.suffix.lower() not in OSP_IMAGE_EXTENSIONS:
                    continue
                if not source_image_path.exists():
                    missing_images.append(original_image_path)
                    continue
                source_path = str(source_image_path.resolve())
                canonical_source_path = source_path.casefold()
                filename = self._safe_image_filename(source_image_path.name)
                filename_by_source.setdefault(canonical_source_path, filename)
                image_references.append(
                    _PackageImageReference(
                        page_row=page_row,
                        attribute_name=attr,
                        canonical_source_path=canonical_source_path,
                        source_path=source_path,
                        filename=filename,
                        page_uid=page_uid,
                    )
                )
        sources_by_filename: dict[str, set[str]] = {}
        for source_path, filename in filename_by_source.items():
            sources_by_filename.setdefault(filename.casefold(), set()).add(source_path)
        for image_reference in image_references:
            package_member_path = package_member_by_source.get(
                image_reference.canonical_source_path
            )
            has_filename_collision = (
                len(sources_by_filename[image_reference.filename.casefold()]) > 1
            )
            direct_member_path = self._package_image_member_path(
                image_reference.filename
            )
            if package_member_path is None:
                if has_filename_collision:
                    preferred_member_path = self._collision_package_image_member_path(
                        image_reference.canonical_source_path,
                        image_reference.filename,
                        image_reference.page_uid,
                    )
                else:
                    preferred_member_path = direct_member_path
                package_member_path = self._reserve_package_image_member_path(
                    preferred_member_path,
                    reserved_member_names,
                )
                package_member_by_source[image_reference.canonical_source_path] = (
                    package_member_path
                )
                package_image_sources[package_member_path] = image_reference.source_path
            if package_member_path.casefold() != direct_member_path.casefold():
                image_reference.page_row[image_reference.attribute_name] = (
                    package_member_path
                )
        return package_data, package_image_sources, missing_images

    def _reserve_package_image_member_path(
        self,
        preferred_member_path: str,
        reserved_member_names: set[str],
    ) -> str:
        member_path = PureWindowsPath(preferred_member_path)
        candidate = preferred_member_path
        suffix_number = 2
        while candidate.casefold() in reserved_member_names:
            candidate = str(
                member_path.with_name(
                    f"{member_path.stem}_{suffix_number}{member_path.suffix}"
                )
            )
            suffix_number += 1
        reserved_member_names.add(candidate.casefold())
        return candidate

    def _safe_path_component(self, value: str, *, default: str) -> str:
        safe = "".join(c if c not in _INVALID_PATH_CHARS else "_" for c in value)
        return safe.strip() or default

    def _clone_raw_bid_data(self, raw_data: RawBidData) -> RawBidData:
        return RawBidData(
            bid_row=dict(raw_data.bid_row),
            bid_tables={
                table: [dict(row) for row in rows]
                for table, rows in raw_data.bid_tables.items()
            },
            page_tables={
                table: [dict(row) for row in rows]
                for table, rows in raw_data.page_tables.items()
            },
            global_tables={
                table: [dict(row) for row in rows]
                for table, rows in raw_data.global_tables.items()
            },
        )

    def _package_image_member_path(self, filename: str) -> str:
        return f"{_PACKAGE_IMAGE_ROOT}\\{self._safe_image_filename(filename)}"

    def _collision_package_image_member_path(
        self, source_key: str, filename: str, page_uid: str
    ) -> str:
        digest = hashlib.sha1(
            source_key.encode("utf-8"), usedforsecurity=False
        ).hexdigest()[:16]
        safe_page_uid = "".join(c if c.isalnum() else "_" for c in page_uid) or "page"
        return (
            f"{_PACKAGE_IMAGE_ROOT}\\{safe_page_uid}_{digest}_"
            f"{self._safe_image_filename(filename)}"
        )

    def _safe_image_filename(self, filename: str) -> str:
        return self._safe_path_component(filename or "image", default="image")

    def _generate_bid_trans_xml(self, tmp_path: Path) -> Path:
        root = ET.Element("XML_ROOT")
        now = datetime.now()
        send_date = now.strftime("%m/%d/%Y %I:%M %p")
        dpc = ET.SubElement(root, "DPC")
        dpc.set("Version", self._version)
        dpc.set("STSGUID", "{" + str(uuid.uuid4()).upper() + "}")
        dpc.set("SendDate", send_date)
        xml_path = tmp_path / "BidTrans.xml"
        xml_str = ET.tostring(root, encoding="unicode")
        formatted = xml_str.replace("><DPC", ">\n<DPC").replace("/></", "/>\n</")
        with open(xml_path, "w", encoding="utf-8") as f:
            f.write(formatted)
        return xml_path
