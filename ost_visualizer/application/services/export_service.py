import logging

from ...domain.entities.config import Config
from ...domain.services.file_error_reasons import describe_write_failure
from ...domain.services.project_data_service import ProjectDataService
from ...shared.texts import (
    EXPORT_SERVICE_LABEL_BID,
    EXPORT_SERVICE_LABEL_UNKNOWN_FORMAT,
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_NO_FILE_WAS_WRITTEN,
    EXPORT_SERVICE_MESSAGE_NO_TAKEOFFS_FOUND_FOR_ANY_OF,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
    EXPORT_SERVICE_MESSAGE_THE_SELECTED_EXPORT_FORMAT_IS_NOT_AVAILABLE,
    EXPORT_SERVICE_TITLE_3D_VIEW,
    PAGE_LABEL_PAGE,
)
from ..dtos.export_dialog_dto import ExportDialogDto
from ..dtos.export_dto import ExportErrorCode, ExportRequestDto, ExportResultDto
from ..dtos.unread_tables import (
    HTML_TABLES,
    MODEL_3D_TABLES,
    unread_when_opened_message,
)
from ..interfaces.i_visualization_provider import IVisualizationProvider
from .page_visualization_metadata_service import PageVisualizationMetadataService

logger = logging.getLogger(__name__)
HTML_EXTENSION = "html"


def export_write_failure_message(error: BaseException) -> str:
    return describe_write_failure(
        error,
        EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
        EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    )


class ExportService:
    def __init__(
        self,
        visualization_provider: IVisualizationProvider,
        project_data_service: ProjectDataService,
        page_metadata_service: PageVisualizationMetadataService,
    ):
        self.project_data = project_data_service
        self._provider = visualization_provider
        self._page_metadata = page_metadata_service

    def get_available_formats(self) -> list[str]:
        return self._provider.get_available_formats()

    def get_strategy(self, format_key: str):
        return self._provider.get_export_strategy(format_key)

    def get_export_dialog_info(
        self, page_uids: list[str], format_key: str
    ) -> ExportDialogDto:
        format_name = ""
        try:
            strategy = self.get_strategy(format_key)
            if not strategy:
                logger.error("Unknown export format key: %s", format_key)
                return ExportDialogDto(
                    success=False,
                    error=EXPORT_SERVICE_MESSAGE_THE_SELECTED_EXPORT_FORMAT_IS_NOT_AVAILABLE,
                    error_code=ExportErrorCode.UNKNOWN_FORMAT,
                )
            format_name = strategy.name
            result = self._collect_takeoffs_for_strategy(page_uids, strategy)
            if result.is_empty():
                return ExportDialogDto(
                    success=False,
                    error=EXPORT_SERVICE_MESSAGE_NO_TAKEOFFS_FOUND_FOR_ANY_OF,
                    error_code=ExportErrorCode.NO_DATA,
                    format_name=format_name,
                )
            page_names = [
                self.project_data.get_page_name(uid) for uid in result.valid_page_uids
            ]
            bid = self.project_data.get_current_bid()
            bid_name = bid.name if bid else EXPORT_SERVICE_LABEL_BID
            return ExportDialogDto(
                success=True,
                dialog_title=strategy.get_dialog_title(result.page_count),
                default_filename=strategy.prepare_filename(bid_name, page_names),
                format_name=format_name,
                extension=strategy.extension,
                valid_pages=result.valid_page_uids,
                takeoffs=result.takeoffs,
                page_names=page_names,
                bid_name=bid_name,
            )
        except Exception:
            logger.exception("Export dialog preparation failed for %s", format_key)
            return ExportDialogDto(
                success=False,
                error=EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
                error_code=ExportErrorCode.UNEXPECTED,
                format_name=format_name,
            )

    def export(self, config: Config, request: ExportRequestDto) -> ExportResultDto:
        format_name = EXPORT_SERVICE_LABEL_UNKNOWN_FORMAT
        try:
            strategy = self.get_strategy(request.format_key)
            if not strategy:
                logger.error("Unknown export format key: %s", request.format_key)
                return ExportResultDto(
                    success=False,
                    format_name=format_name,
                    error_message=(
                        EXPORT_SERVICE_MESSAGE_THE_SELECTED_EXPORT_FORMAT_IS_NOT_AVAILABLE
                    ),
                    error_code=ExportErrorCode.UNKNOWN_FORMAT,
                )
            format_name = strategy.name
            unread_tables = self.project_data.get_unread_tables() & (
                HTML_TABLES if strategy.extension == HTML_EXTENSION else MODEL_3D_TABLES
            )
            if unread_tables:
                return ExportResultDto(
                    success=False,
                    format_name=format_name,
                    error_message=unread_when_opened_message(
                        format_name, unread_tables
                    ),
                    error_code=ExportErrorCode.UNEXPECTED,
                )
            result = self._collect_takeoffs_for_strategy(request.page_uids, strategy)
            if result.is_empty():
                return ExportResultDto(
                    success=False,
                    format_name=format_name,
                    error_message=EXPORT_SERVICE_MESSAGE_NO_TAKEOFFS_FOUND_FOR_ANY_OF,
                    error_code=ExportErrorCode.NO_DATA,
                )
            page_names = [
                self.project_data.get_page_name(uid) for uid in result.valid_page_uids
            ]
            bid = self.project_data.get_current_bid()
            bid_name = bid.name if bid else ""
            pages_without_drawing: list[str] = []
            title = strategy.prepare_title(bid_name, page_names)
            export_options = strategy.get_export_options(
                config, self.project_data.get_page_area_selections()
            )
            conditions = self.project_data.get_bid_conditions()
            if strategy.extension == HTML_EXTENSION:
                conditions = self.project_data.get_bid_conditions_on_listed_layers()
                layers = self.project_data.get_bid_layer_snapshot()
                areas = self.project_data.get_bid_area_snapshot(result.takeoffs)
                pages = self._page_metadata.build_pages(result.valid_page_uids)
                active_page_uid = self._page_metadata.resolve_active_page(
                    result.valid_page_uids, request.active_page_uid
                )
                export_options.update(
                    {
                        "on_page_without_drawing": pages_without_drawing.append,
                        "title": title or EXPORT_SERVICE_TITLE_3D_VIEW,
                        "subtitle": _single_line(bid.notes if bid else ""),
                        "layers": layers,
                        "areas": areas,
                        "pages": pages,
                        "active_page_uid": active_page_uid,
                    }
                )
                if pages:
                    export_options["page_image_layer"] = (
                        self._page_metadata.build_image_layer(result.valid_page_uids)
                    )
            success = strategy.execute_export(
                conditions,
                result.takeoffs,
                request.filename,
                **export_options,
            )
            if success:
                return ExportResultDto(
                    success=True,
                    page_count=result.page_count,
                    format_name=format_name,
                    pages_without_drawing=self._names_of_drawn_pages(
                        pages_without_drawing
                    ),
                )
            logger.warning(
                "%s export strategy returned False for %s",
                format_name,
                request.filename,
            )
            return ExportResultDto(
                success=False,
                format_name=format_name,
                error_message=EXPORT_SERVICE_MESSAGE_NO_FILE_WAS_WRITTEN,
                error_code=ExportErrorCode.WORKER_FAILED,
            )
        except OSError as exc:
            logger.exception("%s export failed for %s", format_name, request.filename)
            return ExportResultDto(
                success=False,
                format_name=format_name,
                error_message=export_write_failure_message(exc),
                error_code=ExportErrorCode.WRITE_FAILED,
            )
        except Exception:
            logger.exception("%s export failed for %s", format_name, request.filename)
            return ExportResultDto(
                success=False,
                format_name=format_name,
                error_message=EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
                error_code=ExportErrorCode.UNEXPECTED,
            )

    def _names_of_drawn_pages(self, page_uids: list[str]) -> tuple[str, ...]:
        pages = [self.project_data.get_page(page_uid) for page_uid in page_uids]
        return tuple(
            page.name or PAGE_LABEL_PAGE.format(uid=page.page_index + 1)
            for page in pages
            if page is not None and (page.has_image or page.overlay_image_path)
        )

    def _collect_takeoffs_for_strategy(self, page_uids: list[str], strategy):
        return self.project_data.collect_takeoffs_for_pages(
            page_uids, visible_only=strategy.extension != HTML_EXTENSION
        )


def _single_line(text: str) -> str:
    return " ".join(str(text or "").split())
