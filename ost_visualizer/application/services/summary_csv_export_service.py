from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...domain.entities.file_extensions import CSV_EXTENSION
from ...domain.services.elevation import (
    elevation_name_collisions,
    strip_elevation_suffix,
)
from ...domain.services.file_error_reasons import describe_write_failure
from ...domain.services.uom_service import get_uom_label
from ...shared.texts import (
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
    SUMMARY_CSV_EXPORT_SERVICE_LABEL_BID,
    SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV,
    SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_FILE,
    SUMMARY_CSV_EXPORT_SERVICE_LABEL_TOTAL,
    SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
)
from ..dtos.condition_summary_dtos import (
    SUMMARY_GROUP_AREA,
    SUMMARY_GROUP_PAGE,
    SUMMARY_GROUP_TYPE,
    SUMMARY_NODE_AREA_DETAIL,
    SUMMARY_NODE_CONDITION,
    SUMMARY_NODE_FOLDER,
    SUMMARY_NODE_GROUP,
    SUMMARY_NODE_MULTI_AREA_TOTAL,
    SUMMARY_UNASSIGNED_LABEL,
    ConditionSummaryGrouping,
    ConditionSummaryNode,
    ConditionSummaryValues,
)
from ..dtos.export_dto import ExportErrorCode, ExportResultDto
from ..use_cases.project.condition_summary_service import ConditionSummaryService

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ...domain.services.project_data_service import ProjectDataService
    from .project_read_service import ProjectReadService

_HEIGHT_ZERO_THRESHOLD = 0.000005


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _ExportRow:
    kind: str
    folder_path: tuple[str, ...]
    page: str
    type_name: str
    area: str
    values: ConditionSummaryValues
    sequence: int


class SummaryCsvExportService:
    FORMAT_NAME = SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV

    def __init__(
        self,
        project_data_service: ProjectDataService,
        project_read_service: ProjectReadService,
        summary_service: ConditionSummaryService | None = None,
    ) -> None:
        self._project_data = project_data_service
        self._project_read = project_read_service
        self._summary_service = summary_service or ConditionSummaryService()

    def default_filename(self) -> str:
        bid = self._project_data.get_current_bid()
        bid_name = (bid.name if bid else "") or SUMMARY_CSV_EXPORT_SERVICE_LABEL_BID
        return SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_FILE.format(
            bid_name=bid_name, extension=CSV_EXTENSION
        )

    def export_current_summary(
        self,
        grouping: ConditionSummaryGrouping,
        filename: str,
        strip_condition_elevations: bool = False,
    ) -> ExportResultDto:
        root = self.build_current_summary(grouping)
        if root is None or not root.children:
            return ExportResultDto(
                success=False,
                format_name=self.FORMAT_NAME,
                error_message=SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
                error_code=ExportErrorCode.NO_DATA,
            )
        try:
            csv_text = self.to_csv_text(root, grouping, strip_condition_elevations)
            if not csv_text:
                return ExportResultDto(
                    success=False,
                    format_name=self.FORMAT_NAME,
                    error_message=SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
                    error_code=ExportErrorCode.NO_DATA,
                )
            with open(filename, "w", encoding="utf-8", newline="") as handle:
                handle.write(csv_text)
            collisions = (
                tuple(elevation_name_collisions(self._condition_names(root)))
                if strip_condition_elevations
                else ()
            )
            return ExportResultDto(
                success=True,
                page_count=1,
                format_name=self.FORMAT_NAME,
                elevation_name_collisions=collisions,
            )
        except OSError as exc:
            logger.exception("Summary CSV write failed for %s", filename)
            return ExportResultDto(
                success=False,
                format_name=self.FORMAT_NAME,
                error_message=describe_write_failure(
                    exc,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                ),
                error_code=ExportErrorCode.WRITE_FAILED,
            )
        except Exception:
            logger.exception("Summary CSV export failed for %s", filename)
            return ExportResultDto(
                success=False,
                format_name=self.FORMAT_NAME,
                error_message=EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
                error_code=ExportErrorCode.UNEXPECTED,
            )

    def build_current_summary(
        self, grouping: ConditionSummaryGrouping
    ) -> ConditionSummaryNode | None:
        bid_ref = self._project_data.get_current_bid_ref()
        if not bid_ref:
            return None
        bid = self._project_data.get_bid(bid_ref)
        project_name = (bid.name or "") if bid else ""
        metric = bool(bid.measure_base) if bid else False
        areas = self._project_read.get_bid_areas(bid_ref.file_path, bid_ref.bid_uid)
        return self._summary_service.build_summary(
            conditions=self._project_data.get_bid_conditions(),
            folders=self._project_data.get_bid_condition_folders(),
            takeoffs=self._project_data.get_all_takeoffs(),
            pages=self._project_data.get_all_pages(),
            areas=areas,
            project_name=project_name,
            grouping=grouping,
            metric=metric,
        )

    def to_csv_text(
        self,
        root: ConditionSummaryNode,
        grouping: ConditionSummaryGrouping,
        strip_condition_elevations: bool = False,
    ) -> str:
        rows = self.to_csv_rows(root, grouping, strip_condition_elevations)
        if not rows:
            return ""
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
        writer.writerows(rows)
        return buffer.getvalue()

    def to_csv_rows(
        self,
        root: ConditionSummaryNode,
        grouping: ConditionSummaryGrouping,
        strip_condition_elevations: bool = False,
    ) -> list[list[str]]:
        export_rows: list[_ExportRow] = []
        self._collect_rows(root, (), {}, export_rows)
        export_rows = self._sort_rows(export_rows, grouping)
        return [
            self._format_row(row, grouping, strip_condition_elevations)
            for row in export_rows
        ]

    @staticmethod
    def _condition_names(root: ConditionSummaryNode) -> list[str]:
        names: dict[str, str] = {}
        pending = [root]
        while pending:
            node = pending.pop()
            if node.kind == SUMMARY_NODE_CONDITION:
                key = node.condition_uid or node.values.number
                names.setdefault(key, node.values.name)
            pending.extend(node.children)
        return list(names.values())

    def _collect_rows(
        self,
        node: ConditionSummaryNode,
        folder_path: tuple[str, ...],
        groups: dict[str, str],
        rows: list[_ExportRow],
        parent_values: ConditionSummaryValues | None = None,
    ) -> None:
        if node.kind == SUMMARY_NODE_FOLDER:
            folder_path = (*folder_path, node.label)
        elif node.kind == SUMMARY_NODE_GROUP:
            groups = dict(groups)
            groups[node.group_level] = node.label
        elif node.kind == SUMMARY_NODE_MULTI_AREA_TOTAL:
            for child in reversed(node.children):
                self._collect_rows(child, folder_path, groups, rows, node.values)
            self._append_row(node.kind, node.values, folder_path, groups, rows)
            return
        elif node.kind == SUMMARY_NODE_AREA_DETAIL:
            values = self._area_detail_values(parent_values, node.values)
            self._append_row(node.kind, values, folder_path, groups, rows)
            return
        elif node.kind == SUMMARY_NODE_CONDITION:
            self._append_row(node.kind, node.values, folder_path, groups, rows)
        for child in node.children:
            self._collect_rows(child, folder_path, groups, rows, parent_values)

    def _append_row(
        self,
        kind: str,
        values: ConditionSummaryValues,
        folder_path: tuple[str, ...],
        groups: dict[str, str],
        rows: list[_ExportRow],
    ) -> None:
        type_name = groups.get(SUMMARY_GROUP_TYPE) or values.type_name
        area = groups.get(SUMMARY_GROUP_AREA) or values.area
        rows.append(
            _ExportRow(
                kind=kind,
                folder_path=folder_path,
                page=groups.get(SUMMARY_GROUP_PAGE, ""),
                type_name=type_name,
                area=area,
                values=values,
                sequence=len(rows),
            )
        )

    @staticmethod
    def _area_detail_values(
        parent_values: ConditionSummaryValues | None,
        detail_values: ConditionSummaryValues,
    ) -> ConditionSummaryValues:
        if parent_values is None:
            return detail_values
        return ConditionSummaryValues(
            number=parent_values.number,
            name=parent_values.name,
            type_name=parent_values.type_name,
            height=parent_values.height,
            height_inches=parent_values.height_inches,
            area=detail_values.area,
            quantity1=detail_values.quantity1,
            uom1=detail_values.uom1,
            quantity2=detail_values.quantity2,
            uom2=detail_values.uom2,
            quantity3=detail_values.quantity3,
            uom3=detail_values.uom3,
            notes=parent_values.notes,
        )

    @staticmethod
    def _is_unassigned_area(area: str) -> bool:
        return not area or area == SUMMARY_UNASSIGNED_LABEL

    @staticmethod
    def _area_column_value(row: _ExportRow) -> str:
        if row.kind == SUMMARY_NODE_MULTI_AREA_TOTAL:
            return SUMMARY_CSV_EXPORT_SERVICE_LABEL_TOTAL
        return SUMMARY_UNASSIGNED_LABEL

    def _sort_rows(
        self, rows: Sequence[_ExportRow], grouping: ConditionSummaryGrouping
    ) -> list[_ExportRow]:
        if not rows:
            return []
        page_order = self._encounter_order(rows, lambda row: row.page)
        area_order = self._encounter_order(rows, lambda row: row.area)

        def natural(row: _ExportRow) -> tuple:
            return (row.sequence,)

        def type_key(row: _ExportRow) -> tuple:
            return (row.type_name.lower(), row.type_name)

        def page_key(row: _ExportRow) -> tuple:
            return (page_order[row.page], row.page.lower(), row.page)

        def area_key(row: _ExportRow) -> tuple:
            return (area_order[row.area], row.area.lower(), row.area)

        def area_only_key(row: _ExportRow) -> tuple:
            return (
                0 if self._is_unassigned_area(row.area) else 1,
                area_order[row.area],
                row.area.lower(),
                row.area,
            )

        if grouping.by_page and grouping.by_area:
            return sorted(
                rows, key=lambda row: (page_key(row), area_key(row), natural(row))
            )
        if grouping.by_page and grouping.by_type:
            return sorted(
                rows, key=lambda row: (type_key(row), page_key(row), natural(row))
            )
        if grouping.by_page:
            return sorted(rows, key=lambda row: (page_key(row), natural(row)))
        if grouping.by_type and grouping.by_area:
            return sorted(
                rows, key=lambda row: (type_key(row), area_key(row), natural(row))
            )
        if grouping.by_type:
            return sorted(rows, key=lambda row: (type_key(row), natural(row)))
        if grouping.by_area:
            return sorted(rows, key=lambda row: (area_only_key(row), natural(row)))
        return list(rows)

    @staticmethod
    def _encounter_order(
        rows: Sequence[_ExportRow], value_for_row: Callable[[_ExportRow], str]
    ) -> dict[str, int]:
        order: dict[str, int] = {}
        for row in rows:
            value = value_for_row(row)
            if value not in order:
                order[value] = len(order)
        return order

    def _format_row(
        self,
        row: _ExportRow,
        grouping: ConditionSummaryGrouping,
        strip_condition_elevations: bool = False,
    ) -> list[str]:
        values = row.values
        condition_name = (
            strip_elevation_suffix(values.name)
            if strip_condition_elevations
            else values.name
        )
        first_folder = row.folder_path[0] if row.folder_path else ""
        pre_type_group = row.area
        if row.kind == SUMMARY_NODE_MULTI_AREA_TOTAL:
            first_folder = ""
            pre_type_group = ""
        cells = [
            first_folder,
            (
                row.page
                if grouping.by_page and row.kind != SUMMARY_NODE_MULTI_AREA_TOTAL
                else ""
            ),
            pre_type_group,
            row.type_name if row.kind != SUMMARY_NODE_MULTI_AREA_TOTAL else "",
            values.number if row.kind != SUMMARY_NODE_MULTI_AREA_TOTAL else "",
            condition_name if row.kind != SUMMARY_NODE_MULTI_AREA_TOTAL else "",
            (
                self._format_height(values.height_inches)
                if row.kind != SUMMARY_NODE_MULTI_AREA_TOTAL
                else ""
            ),
        ]
        if self._include_area_column(grouping):
            cells.append(self._area_column_value(row))
        cells.extend(
            [
                self._format_quantity(values.quantity1, values.uom1),
                self._format_uom(values.uom1),
                self._format_quantity(values.quantity2, values.uom2),
                self._format_uom(values.uom2),
                self._format_quantity(values.quantity3, values.uom3),
                self._format_uom(values.uom3),
                values.notes,
            ]
        )
        return cells

    @staticmethod
    def _include_area_column(grouping: ConditionSummaryGrouping) -> bool:
        return (not grouping.by_area) or grouping.by_page

    @staticmethod
    def _format_height(value: float) -> str:
        if abs(value) < _HEIGHT_ZERO_THRESHOLD:
            return "0"
        return f"{value:.5f}"

    @staticmethod
    def _format_quantity(value: float, _uom_code: int) -> str:
        return str(round(value))

    @staticmethod
    def _format_uom(uom_code: int) -> str:
        if int(uom_code or 0) == -1:
            return "IN"
        return get_uom_label(uom_code)
