import logging
import os
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from PySide6 import QtWidgets
from shiboken6 import isValid

from ...application.dtos.annotation_caption_dto import AnnotationCaptionSettingsDto
from ...application.dtos.export_dto import (
    ExportErrorCode,
    ExportProgressCallback,
    ExportRequestDto,
    ExportResultDto,
)
from ...application.dtos.page_export_data_dto import PageExportData
from ...application.dtos.unread_tables import (
    PDF_TABLES,
    UnreadTableError,
    unread_tables_message,
    unread_when_opened_message,
)
from ...application.interfaces.i_pdf_exporter import PdfElevationCallouts
from ...domain.entities.annotation_caption import AnnotationCaptionId
from ...domain.entities.file_extensions import (
    CSV_EXTENSION,
    PDF_EXTENSION,
    is_csv_suffix,
    is_pdf_suffix,
)
from ...domain.services.elevation import (
    elevation_name_collisions,
    strip_raw_condition_elevations,
)
from ...domain.services.file_names import bid_name_for_filename, page_name_for_filename
from ...shared.texts import (
    EXPORT_SERVICE_MESSAGE_NO_TAKEOFFS_FOUND_FOR_ANY_OF,
    SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
)
from ..components.progress_dialog import ProgressDialog, ProgressReporter
from ..texts import (
    EXPORT_HANDLER_FILE_FILTER_ALL_FILES,
    EXPORT_HANDLER_FILE_FILTER_CSV_FILES_CSV_ALL_FILES,
    EXPORT_HANDLER_FILE_FILTER_FILES_ALL_FILES,
    EXPORT_HANDLER_FILE_FILTER_PDF_FILES_PDF_ALL_FILES,
    EXPORT_HANDLER_LABEL_BID_AND_PAGE,
    EXPORT_HANDLER_LABEL_PAGES_PDF,
    EXPORT_HANDLER_MESSAGE_A_SELECTED_PAGE_CHANGED_BEFORE_THE,
    EXPORT_HANDLER_MESSAGE_AFTER_DROPPING_ELEVATIONS_CONDITION_NAME_BECAME_IDENTICAL,
    EXPORT_HANDLER_MESSAGE_AFTER_DROPPING_ELEVATIONS_CONDITION_NAMES_BECAME_IDENTICAL,
    EXPORT_HANDLER_MESSAGE_ALREADY_EXISTS_DO_YOU_WANT_TO,
    EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF,
    EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE,
    EXPORT_HANDLER_MESSAGE_NO_VALID_PAGES_SELECTED_FOR_EXPORT,
    EXPORT_HANDLER_MESSAGE_PLEASE_LOAD_A_DATABASE_AND_SELECT,
    EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_BID_TO,
    EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_ONE_PAGE_TO,
    EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGE_TO,
    EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGES_TO,
    EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_SUMMARY_TO,
    EXPORT_HANDLER_MESSAGE_THE_DRAWING_OF_PAGE_IS_NOT_IN_THE_HTML_FILE,
    EXPORT_HANDLER_MESSAGE_THE_DRAWINGS_OF_PAGES_ARE_NOT_IN_THE_HTML_FILE,
    EXPORT_HANDLER_MESSAGE_THE_SELECTED_BID_OR_PAGE_CHANGED,
    EXPORT_HANDLER_TEXT_NAMES_AND_MORE,
    EXPORT_HANDLER_TITLE_DRAWING_LEFT_OUT,
    EXPORT_HANDLER_TITLE_EXPORT_BID_AS_OSP_PACKAGE,
    EXPORT_HANDLER_TITLE_EXPORT_BID_AS_OST,
    EXPORT_HANDLER_TITLE_EXPORT_CANCELLED,
    EXPORT_HANDLER_TITLE_EXPORT_COMPLETE,
    EXPORT_HANDLER_TITLE_EXPORT_ERROR,
    EXPORT_HANDLER_TITLE_EXPORT_PAGE_AS_PDF,
    EXPORT_HANDLER_TITLE_EXPORT_PAGES_AS_PDF,
    EXPORT_HANDLER_TITLE_EXPORT_SUMMARY_AS_CSV,
    EXPORT_HANDLER_TITLE_INVALID_SAVE_LOCATION,
    EXPORT_HANDLER_TITLE_NO_BID_SELECTED,
    EXPORT_HANDLER_TITLE_NO_DATA,
    EXPORT_HANDLER_TITLE_NO_VALID_PAGES,
    EXPORT_HANDLER_TITLE_OVERLAY_LEFT_OUT,
    EXPORT_HANDLER_TITLE_REPLACE_FILE,
    PROGRESS_DIALOG_LABEL_EXPORTING,
)
from ..utils.messagebox import confirm, show_error, show_info, show_warning
from ..utils.qt_lifecycle import delete_later_if_valid

logger = logging.getLogger(__name__)


def _path_identity(path: str) -> str:
    resolved = os.path.realpath(os.path.abspath(path))
    folded = resolved.casefold()
    if folded.startswith("\\\\?\\unc\\"):
        resolved = "\\\\" + resolved[8:]
    elif folded.startswith("\\\\?\\"):
        resolved = resolved[4:]
    return os.path.normcase(resolved)


_COLLISION_NOTE_MAX_NAMES = 3


def _elevation_collision_note(collisions) -> str:
    if not collisions:
        return ""
    shown = ", ".join(
        f'"{" ".join(name.split())}" ({count})'
        for name, count in collisions[:_COLLISION_NOTE_MAX_NAMES]
    )
    hidden = len(collisions) - _COLLISION_NOTE_MAX_NAMES
    if hidden > 0:
        shown = EXPORT_HANDLER_TEXT_NAMES_AND_MORE.format(
            shown=shown, hidden_count=hidden
        )
    if len(collisions) == 1:
        return EXPORT_HANDLER_MESSAGE_AFTER_DROPPING_ELEVATIONS_CONDITION_NAME_BECAME_IDENTICAL.format(
            shown=shown
        )
    return EXPORT_HANDLER_MESSAGE_AFTER_DROPPING_ELEVATIONS_CONDITION_NAMES_BECAME_IDENTICAL.format(
        collision_count=len(collisions), shown=shown
    )


def _progress_callback(
    reporter: ProgressReporter | None,
) -> ExportProgressCallback | None:
    if not reporter:
        return None
    return lambda _current, _total, description: reporter.report(description)


class ExportHandler:
    def __init__(
        self,
        window,
        *,
        config_model,
        export_service,
        summary_csv_export_service,
        project_data_service,
        pdf_exporter,
        ost_exporter,
        osp_exporter,
        database_reader,
        deferred_persistence_manager,
    ):
        self.window = window
        self.config_model = config_model
        self.export_service = export_service
        self.summary_csv_export_service = summary_csv_export_service
        self.project_data = project_data_service
        self.pdf_exporter = pdf_exporter
        self.ost_exporter = ost_exporter
        self.osp_exporter = osp_exporter
        self._database_reader = database_reader
        self._deferred_persistence = deferred_persistence_manager

    def _flush_deferred_persistence(self) -> bool:
        return bool(self._deferred_persistence.flush())

    def _current_bid_context(self):
        return self.project_data.get_current_bid_ref()

    def _export_context_is_current(self, bid_ref, bid, pages=None) -> bool:
        if not isValid(self.window):
            return False
        if (
            bid_ref
            and self._current_bid_context() == bid_ref
            and self.project_data.get_current_bid() is bid
            and all(
                self.project_data.get_page(page.uid) is page for page in (pages or ())
            )
        ):
            return True
        show_warning(
            self.window,
            EXPORT_HANDLER_TITLE_EXPORT_CANCELLED,
            EXPORT_HANDLER_MESSAGE_THE_SELECTED_BID_OR_PAGE_CHANGED,
        )
        return False

    def export_format(
        self,
        format_key: str,
        page_uids: list[str] | None = None,
        active_page_uid: str | None = None,
    ) -> None:
        if not self._flush_deferred_persistence():
            return
        if not page_uids:
            return
        requested_page_uids = list(page_uids)
        bid_ref = self._current_bid_context()
        bid = self.project_data.get_current_bid()
        if not bid_ref or bid is None:
            return
        dialog_info = self.export_service.get_export_dialog_info(
            requested_page_uids, format_key
        )
        if not dialog_info.success:
            self._on_export_preparation_error(dialog_info)
            return
        valid_page_uids = list(dialog_info.valid_pages)
        page_owners = [
            self.project_data.get_page(page_uid) for page_uid in valid_page_uids
        ]
        if any(page is None for page in page_owners):
            show_warning(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_CANCELLED,
                EXPORT_HANDLER_MESSAGE_A_SELECTED_PAGE_CHANGED_BEFORE_THE,
            )
            return
        filename = self._show_save_dialog(dialog_info)
        if not filename:
            return
        if not self._export_context_is_current(bid_ref, bid, page_owners):
            return
        request = ExportRequestDto(
            page_uids=requested_page_uids,
            format_key=format_key,
            filename=filename,
            active_page_uid=active_page_uid,
        )
        self._execute_export(request)

    def export_as_pdf(self, page_uids: list[str] | None = None) -> None:
        if not self._flush_deferred_persistence():
            return
        if not page_uids:
            return
        page_uids = list(page_uids)
        bid_ref = self._current_bid_context()
        bid = self.project_data.get_current_bid()
        if not bid_ref or bid is None:
            return
        filename = self._select_pdf_export_filename(bid_ref, bid, page_uids)
        if not filename:
            return
        unread_tables = self.project_data.get_unread_tables() & PDF_TABLES
        if unread_tables:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                unread_when_opened_message("PDF", unread_tables),
            )
            return
        pages_data = self._build_pdf_export_snapshot(page_uids)
        source_path_identities = {
            _path_identity(path)
            for page_data in pages_data
            for path in (
                page_data.page.image_path,
                page_data.page.overlay_image_path,
            )
            if path
        }
        if _path_identity(filename) in source_path_identities:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_INVALID_SAVE_LOCATION,
                EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE,
            )
            return
        try:
            bid_annotations = deepcopy(self.project_data.get_all_annotations())
            config = self.config_model.snapshot()
            page_area_selections = deepcopy(
                self.project_data.get_page_area_selections()
            )
            caption_settings = AnnotationCaptionSettingsDto(
                enabled=config.pdf_annotation_captions_enabled,
                selected_ids=tuple(
                    AnnotationCaptionId(value)
                    for value in config.pdf_annotation_caption_ids
                ),
            )
            reporter = ProgressReporter()
            dialog = ProgressDialog(
                filename,
                lambda: self.pdf_exporter.export(
                    pages_data,
                    filename,
                    config.display_mode_2d,
                    config.grayscale_enabled,
                    caption_settings=caption_settings,
                    elevation_callouts=PdfElevationCallouts(
                        enabled=config.pdf_elevation_callouts_enabled,
                        settings=config.elevation_callout_settings(),
                        color=config.pdf_elevation_callout_color,
                    ),
                    inactive_object_color=config.inactive_object_color,
                    page_area_selections=page_area_selections,
                    bid_annotations=bid_annotations,
                    on_progress=_progress_callback(reporter),
                ),
                parent=self.window,
                reporter=reporter,
                label_text=PROGRESS_DIALOG_LABEL_EXPORTING,
            )
            try:
                dialog.exec()
                result = dialog.result
                worker_error = dialog.error
            finally:
                dialog.cleanup()
                delete_later_if_valid(dialog)
            if not isValid(self.window):
                return
            if result and result.success:
                if len(pages_data) == 1:
                    msg = EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGE_TO.format(
                        filename=filename
                    )
                else:
                    msg = EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGES_TO.format(
                        page_count=len(pages_data), filename=filename
                    )
                if result.warnings:
                    msg = "\n\n".join((msg, *result.warnings))
                show_info(self.window, EXPORT_HANDLER_TITLE_EXPORT_COMPLETE, msg)
                if result.left_out_overlays and isValid(self.window):
                    show_warning(
                        self.window,
                        EXPORT_HANDLER_TITLE_OVERLAY_LEFT_OUT,
                        "\n\n".join(result.left_out_overlays),
                    )
            else:
                self._report_export_failure("PDF", result, worker_error)
        except Exception as exc:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF.format(
                    format_name="PDF"
                ),
                exc,
                context="Error exporting PDF",
            )

    def _select_pdf_export_filename(self, bid_ref, bid, page_uids: list[str]):
        valid_pages = []
        for page_uid in page_uids:
            page = self.project_data.get_page(page_uid)
            if not page:
                continue
            valid_pages.append(page)
        if not valid_pages:
            show_warning(
                self.window,
                EXPORT_HANDLER_TITLE_NO_VALID_PAGES,
                EXPORT_HANDLER_MESSAGE_NO_VALID_PAGES_SELECTED_FOR_EXPORT,
            )
            return None
        bid_name = bid_name_for_filename(bid.name)
        if len(valid_pages) == 1:
            default_filename = EXPORT_HANDLER_LABEL_BID_AND_PAGE.format(
                bid_name=bid_name,
                page_name=page_name_for_filename(valid_pages[0].name),
            )
            if not is_pdf_suffix(default_filename):
                default_filename = f"{default_filename}{PDF_EXTENSION}"
            dialog_title = EXPORT_HANDLER_TITLE_EXPORT_PAGE_AS_PDF
        else:
            default_filename = EXPORT_HANDLER_LABEL_PAGES_PDF.format(
                bid_name=bid_name, page_count=len(valid_pages)
            )
            dialog_title = EXPORT_HANDLER_TITLE_EXPORT_PAGES_AS_PDF.format(
                valid_pages_count=len(valid_pages)
            )
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.window,
            dialog_title,
            default_filename,
            EXPORT_HANDLER_FILE_FILTER_PDF_FILES_PDF_ALL_FILES,
        )
        if not filename:
            return None
        if not self._export_context_is_current(bid_ref, bid, valid_pages):
            return None
        return filename

    def _build_pdf_export_snapshot(self, page_uids: list[str]) -> list[PageExportData]:
        bid_conditions = deepcopy(self.project_data.get_bid_conditions())
        pages_data: list[PageExportData] = []
        for page_uid in page_uids:
            page = self.project_data.get_page(page_uid)
            if not page:
                continue
            pages_data.append(
                PageExportData(
                    page=deepcopy(page),
                    bid_takeoffs=deepcopy(
                        self.project_data.get_page_takeoffs(page_uid)
                    ),
                    bid_conditions=bid_conditions,
                )
            )
        return pages_data

    def export_summary_csv(self) -> None:
        if not self._flush_deferred_persistence():
            return
        bid_ref = self._current_bid_context()
        bid = self.project_data.get_current_bid()
        if not bid_ref or bid is None:
            return
        default_filename = self.summary_csv_export_service.default_filename()
        if not is_csv_suffix(default_filename):
            default_filename = f"{default_filename}{CSV_EXTENSION}"
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.window,
            EXPORT_HANDLER_TITLE_EXPORT_SUMMARY_AS_CSV,
            default_filename,
            EXPORT_HANDLER_FILE_FILTER_CSV_FILES_CSV_ALL_FILES,
        )
        if not filename:
            return
        if not self._export_context_is_current(bid_ref, bid):
            return
        if not is_csv_suffix(filename):
            filename = f"{filename}{CSV_EXTENSION}"
            if os.path.isfile(filename) and not (
                self._confirm_replace(filename)
                and self._export_context_is_current(bid_ref, bid)
            ):
                return
        grouping = self.window.get_summary_grouping()
        result = self.summary_csv_export_service.export_current_summary(
            grouping,
            filename,
            strip_condition_elevations=(
                self.config_model.snapshot().csv_export_drop_condition_elevation
            ),
        )
        if result.success:
            show_info(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_COMPLETE,
                EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_SUMMARY_TO.format(
                    filename=filename,
                    elevation_collision_note=_elevation_collision_note(
                        result.elevation_name_collisions
                    ),
                ),
            )
            return
        if result.error_code == ExportErrorCode.NO_DATA:
            show_warning(
                self.window,
                EXPORT_HANDLER_TITLE_NO_DATA,
                result.error_message
                or SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
            )
            return
        show_error(
            self.window,
            EXPORT_HANDLER_TITLE_EXPORT_ERROR,
            result.error_message
            or EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF.format(
                format_name=result.format_name
            ),
        )

    def _confirm_replace(self, filename: str) -> bool:
        return confirm(
            self.window,
            EXPORT_HANDLER_TITLE_REPLACE_FILE,
            EXPORT_HANDLER_MESSAGE_ALREADY_EXISTS_DO_YOU_WANT_TO.format(
                filename=filename
            ),
        )

    def export_as_ost(self) -> None:
        if not self._flush_deferred_persistence():
            return

        def make_export(raw_data, filename, _bid_name, reporter):
            return lambda: self.ost_exporter.export(
                raw_data, filename, on_progress=_progress_callback(reporter)
            )

        self._export_bid_file(
            format_name="OST",
            extension="ost",
            dialog_title=EXPORT_HANDLER_TITLE_EXPORT_BID_AS_OST,
            make_export_fn=make_export,
        )

    def export_as_osp(self) -> None:
        if not self._flush_deferred_persistence():
            return

        def make_export(raw_data, filename, bid_name, reporter):
            return lambda: self.osp_exporter.export(
                raw_data,
                filename,
                bid_name,
                on_progress=_progress_callback(reporter),
            )

        self._export_bid_file(
            format_name="OSP",
            extension="osp",
            dialog_title=EXPORT_HANDLER_TITLE_EXPORT_BID_AS_OSP_PACKAGE,
            make_export_fn=make_export,
        )

    def _export_bid_file(
        self,
        format_name: str,
        extension: str,
        dialog_title: str,
        make_export_fn: Callable[
            [Any, str, str, ProgressReporter | None], Callable[[], Any]
        ],
    ) -> None:
        bid_ref = self.project_data.get_current_bid_ref()
        if not bid_ref:
            show_warning(
                self.window,
                EXPORT_HANDLER_TITLE_NO_BID_SELECTED,
                EXPORT_HANDLER_MESSAGE_PLEASE_LOAD_A_DATABASE_AND_SELECT,
            )
            return
        bid = self.project_data.get_current_bid()
        if bid is None:
            show_warning(
                self.window,
                EXPORT_HANDLER_TITLE_NO_BID_SELECTED,
                EXPORT_HANDLER_MESSAGE_PLEASE_LOAD_A_DATABASE_AND_SELECT,
            )
            return
        bid_name = bid.name
        default_filename = f"{bid_name_for_filename(bid_name)}.{extension}"
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.window,
            dialog_title,
            default_filename,
            EXPORT_HANDLER_FILE_FILTER_FILES_ALL_FILES.format(
                format_name=format_name, extension=extension
            ),
        )
        if not filename:
            return
        if not self._export_context_is_current(bid_ref, bid):
            return
        try:
            raw_data = self._database_reader.get_raw_bid_data(
                bid_ref.file_path, bid_ref.bid_uid
            )
            collisions = ()
            if self.config_model.snapshot().ost_osp_export_drop_condition_elevation:
                collisions = tuple(
                    elevation_name_collisions(
                        row["Name"]
                        for row in raw_data.bid_tables.get("BidConditions", [])
                        if "Name" in row
                    )
                )
                raw_data = strip_raw_condition_elevations(raw_data)
            reporter = ProgressReporter()
            dialog = ProgressDialog(
                filename,
                make_export_fn(raw_data, filename, bid_name, reporter),
                parent=self.window,
                reporter=reporter,
                label_text=PROGRESS_DIALOG_LABEL_EXPORTING,
            )
            try:
                dialog.exec()
                result = dialog.result
                worker_error = dialog.error
            finally:
                dialog.cleanup()
                delete_later_if_valid(dialog)
            if not isValid(self.window):
                return
            if result and result.success:
                msg = EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_BID_TO.format(
                    filename=filename,
                    elevation_collision_note=_elevation_collision_note(collisions),
                )
                if result.warnings:
                    msg = "\n\n".join((msg, *result.warnings))
                show_info(self.window, EXPORT_HANDLER_TITLE_EXPORT_COMPLETE, msg)
                return
            self._report_export_failure(format_name, result, worker_error)
        except UnreadTableError as exc:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                unread_tables_message(format_name, {exc.table}),
                exc,
                context=f"Error exporting {format_name}",
            )
        except Exception as exc:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF.format(
                    format_name=format_name
                ),
                exc,
                context=f"Error exporting {format_name}",
            )

    def _report_export_failure(
        self,
        format_name: str,
        result: ExportResultDto | None,
        worker_error: Exception | None,
    ) -> None:
        error_msg = result.error_message if result is not None else None
        message = error_msg or (
            EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF.format(
                format_name=format_name
            )
        )
        if worker_error is not None:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                message,
                worker_error,
                context=f"{format_name} export worker raised: {worker_error}",
            )
        elif not error_msg:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                message,
                context=f"{format_name} export failed: no result",
            )
        else:
            show_error(self.window, EXPORT_HANDLER_TITLE_EXPORT_ERROR, message)

    def _on_export_preparation_error(self, dialog_info) -> None:
        if dialog_info.error_code == ExportErrorCode.NO_DATA:
            show_warning(
                self.window,
                EXPORT_HANDLER_TITLE_NO_DATA,
                dialog_info.error
                or EXPORT_SERVICE_MESSAGE_NO_TAKEOFFS_FOUND_FOR_ANY_OF,
            )
        else:
            show_error(
                self.window, EXPORT_HANDLER_TITLE_EXPORT_ERROR, dialog_info.error
            )

    def _show_save_dialog(self, dialog_info) -> str | None:
        filter_str = EXPORT_HANDLER_FILE_FILTER_ALL_FILES.format(
            format_name=dialog_info.format_name, extension=dialog_info.extension
        )
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.window,
            dialog_info.dialog_title,
            dialog_info.default_filename,
            filter_str,
        )
        return filename or None

    def _show_pages_without_drawing(self, page_names: tuple[str, ...]) -> None:
        names = ", ".join(page_names)
        show_warning(
            self.window,
            EXPORT_HANDLER_TITLE_DRAWING_LEFT_OUT,
            (
                EXPORT_HANDLER_MESSAGE_THE_DRAWING_OF_PAGE_IS_NOT_IN_THE_HTML_FILE
                if len(page_names) == 1
                else EXPORT_HANDLER_MESSAGE_THE_DRAWINGS_OF_PAGES_ARE_NOT_IN_THE_HTML_FILE
            ).format(page_name=names, page_names=names),
        )

    def _execute_export(self, request: ExportRequestDto) -> None:
        result = self.export_service.export(self.config_model.snapshot(), request)
        if result.success:
            show_info(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_COMPLETE,
                (
                    EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_ONE_PAGE_TO
                    if result.page_count == 1
                    else EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGES_TO
                ).format(page_count=result.page_count, filename=request.filename),
            )
            if result.pages_without_drawing and isValid(self.window):
                self._show_pages_without_drawing(result.pages_without_drawing)
        else:
            show_error(
                self.window,
                EXPORT_HANDLER_TITLE_EXPORT_ERROR,
                result.error_message
                or EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF.format(
                    format_name=result.format_name
                ),
            )
