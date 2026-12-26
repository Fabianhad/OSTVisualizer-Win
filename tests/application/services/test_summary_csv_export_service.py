import csv
import io
import itertools
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.application.dtos.condition_summary_dtos import (
    SUMMARY_GROUP_AREA,
    SUMMARY_GROUP_PAGE,
    SUMMARY_NODE_CONDITION,
    SUMMARY_NODE_FOLDER,
    SUMMARY_NODE_ROOT,
    ConditionSummaryGrouping,
    ConditionSummaryNode,
    ConditionSummaryValues,
)
from ost_visualizer.application.dtos.export_dto import ExportErrorCode, ExportResultDto
from ost_visualizer.application.services import (
    summary_csv_export_service as service_module,
)
from ost_visualizer.application.services.summary_csv_export_service import (
    SummaryCsvExportService,
)
from ost_visualizer.application.use_cases.project.condition_summary_service import (
    ConditionSummaryService,
)
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.uom_service import (
    CALC_AREA,
    CALC_AREA_PERIMETER,
    CALC_AREA_VOLUME,
    CALC_COUNT,
    UOM_CUBIC_FEET,
    UOM_CUBIC_YARDS,
    UOM_EACH,
    UOM_LINEAR_FEET,
    UOM_SQUARE_FEET,
)
from ost_visualizer.shared.texts import (
    CONDITION_SUMMARY_SERVICE_LABEL_CONDITIONS_PROJECT,
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV,
    SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
)
from tests.helpers.denied_folder import no_new_files
from tests.helpers.file_in_use import SHARE_NOTHING, SHARE_READING, OtherProgram

_ACCESS_DENIED = (
    "The file could not be written. Access to the file was denied. Check that you have "
    "permission to use the file and its folder."
)
_NOT_REPLACED = (
    "The file could not be replaced. It may be open in another program. Close it there "
    "and try again, or check that you have permission to change the file."
)


def _summary_read_borrowed_another_bid() -> AssertionError:
    return AssertionError("Summary read borrowed another Bid")


def _summary_read_borrowed_another_database_bid() -> AssertionError:
    return AssertionError("Summary read borrowed another database/Bid")


class _ProjectData:
    def __init__(self, conditions, folders, takeoffs, pages):
        self.bid = Bid(uid="bid", name="Bid", measure_base=False)
        self.bid_ref = BidRef("db.mdb", "bid")
        self.conditions = conditions
        self.folders = folders
        self.takeoffs = takeoffs
        self.pages = pages

    def get_current_bid(self):
        return self.bid

    def get_current_bid_ref(self):
        return self.bid_ref

    def get_bid(self, ref):
        if ref != self.bid_ref:
            raise _summary_read_borrowed_another_bid()
        return self.bid

    def get_bid_conditions(self):
        return self.conditions

    def get_bid_condition_folders(self):
        return self.folders

    def get_all_takeoffs(self):
        return self.takeoffs

    def get_all_pages(self):
        return self.pages


class _ProjectRead:
    def __init__(self, areas):
        self.areas = areas
        self.calls = []

    def get_bid_areas(self, file_path, bid_uid):
        self.calls.append((file_path, bid_uid))
        if (file_path, bid_uid) != ("db.mdb", "bid"):
            raise _summary_read_borrowed_another_database_bid()
        return list(self.areas)


class SummaryCsvExportServiceTests(unittest.TestCase):
    def setUp(self):
        self.summary_service = ConditionSummaryService()
        self.folders = {
            "building": BidConditionFolder(uid="building", name="BLDG"),
            "level": BidConditionFolder(
                uid="level", name="L1 FDN", parent_uid="building"
            ),
        }
        self.conditions = {
            "c1": self._condition(
                "c1",
                ref_no=1,
                name="Cond B",
                type_name="Type B",
                height=0.0,
                notes="note b",
            ),
            "c2": self._condition(
                "c2",
                ref_no=2,
                name="Cond A",
                type_name="Type A",
                height=12.0,
                notes="note a",
            ),
            "unused": self._condition(
                "unused",
                ref_no=3,
                name="Unused",
                type_name="Type A",
                height=24.0,
                notes="unused",
            ),
        }
        self.pages = [
            Page(uid="p1", name="Z-First.pdf", sequence=1),
            Page(uid="p2", name="A-Second.pdf", sequence=2),
        ]
        self.areas = [
            BidArea(
                uid="a1", bid_uid="bid", parent_uid="", name="Area One", sequence=1
            ),
            BidArea(
                uid="a2", bid_uid="bid", parent_uid="", name="Area Two", sequence=2
            ),
        ]
        self.takeoffs = [
            Takeoff(uid="t1", condition_uid="c1", page_uid="p1", area_uid="a2"),
            Takeoff(uid="t2", condition_uid="c2", page_uid="p2", area_uid="a1"),
        ]
        self.project_data = _ProjectData(
            self.conditions, self.folders, self.takeoffs, self.pages
        )
        self.project_read = _ProjectRead(self.areas)
        self.csv_service = SummaryCsvExportService(
            self.project_data, self.project_read, self.summary_service
        )

    def _condition(self, uid, *, ref_no, name, type_name, height, notes):
        return Condition(
            uid=uid,
            name=name,
            condition_type=Condition.TYPE_COUNT,
            height=height,
            cdn_type_uid=f"type-{type_name}",
            cdn_type_name=type_name,
            folder_uid="level",
            uom1=UOM_EACH,
            calc_type1=CALC_COUNT,
            uom2=UOM_SQUARE_FEET,
            uom3=UOM_CUBIC_YARDS,
            ref_no=ref_no,
            notes=notes,
        )

    def _rows(self, grouping):
        root = self.summary_service.build_summary(
            conditions=self.conditions,
            folders=self.folders,
            takeoffs=self.takeoffs,
            pages=self.pages,
            areas=self.areas,
            project_name="Bid",
            grouping=grouping,
        )
        return self.csv_service.to_csv_rows(root, grouping)

    def _row(
        self,
        *,
        page,
        type_name,
        number,
        name,
        height,
        group_label="L1 FDN",
        area="(unassigned)",
        notes,
    ):
        cells = ["BLDG", page, group_label, type_name, number, name, height]
        if area is not None:
            cells.append(area)
        cells.extend(["1", "EA", "0", "SF", "0", "CY", notes])
        return cells

    def test_no_grouping_csv_matches_example_structure(self):
        self.assertEqual(
            self._rows(ConditionSummaryGrouping()),
            [
                self._row(
                    page="",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
                self._row(
                    page="",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
            ],
        )

    def test_group_by_area_csv_puts_area_before_type_without_page_grouping(self):
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_area=True)),
            [
                self._row(
                    page="",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    area=None,
                    notes="note a",
                ),
                self._row(
                    page="",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    area=None,
                    notes="note b",
                ),
            ],
        )

    def test_group_by_type_csv_matches_example_structure(self):
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_type=True)),
            [
                self._row(
                    page="",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
                self._row(
                    page="",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
            ],
        )

    def test_group_by_page_csv_matches_example_structure(self):
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_page=True)),
            [
                self._row(
                    page="Z-First.pdf",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
                self._row(
                    page="A-Second.pdf",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
            ],
        )

    def test_group_by_type_area_csv_matches_example_structure(self):
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_type=True, by_area=True)),
            [
                self._row(
                    page="",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    area=None,
                    notes="note a",
                ),
                self._row(
                    page="",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    area=None,
                    notes="note b",
                ),
            ],
        )

    def test_group_by_page_area_csv_includes_area_column_like_examples(self):
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_page=True, by_area=True)),
            [
                self._row(
                    page="Z-First.pdf",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
                self._row(
                    page="A-Second.pdf",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
            ],
        )

    def test_group_by_page_type_csv_matches_example_type_first_order(self):
        rows = self._rows(ConditionSummaryGrouping(by_page=True, by_type=True))
        self.assertEqual(
            rows,
            [
                self._row(
                    page="A-Second.pdf",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
                self._row(
                    page="Z-First.pdf",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
            ],
        )

    def test_group_by_page_type_area_csv_matches_example_page_area_order(self):
        self.assertEqual(
            self._rows(
                ConditionSummaryGrouping(by_page=True, by_type=True, by_area=True)
            ),
            [
                self._row(
                    page="Z-First.pdf",
                    group_label="Area Two",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
                self._row(
                    page="A-Second.pdf",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
            ],
        )

    def test_conditions_without_placed_takeoffs_are_excluded(self):
        rows = self._rows(ConditionSummaryGrouping(by_type=True))
        self.assertEqual([row[5] for row in rows], ["Cond A", "Cond B"])
        self.assertNotIn("Unused", [cell for row in rows for cell in row])

    def test_multi_area_total_and_detail_rows_export(self):
        root = self.summary_service.build_summary(
            conditions={"c2": self.conditions["c2"]},
            folders=self.folders,
            takeoffs=[
                Takeoff(uid="t2", condition_uid="c2", page_uid="p1", area_uid="a1"),
                Takeoff(uid="t3", condition_uid="c2", page_uid="p1", area_uid="a2"),
            ],
            pages=self.pages,
            areas=self.areas,
            project_name="Bid",
            grouping=ConditionSummaryGrouping(),
        )
        rows = self.csv_service.to_csv_rows(root, ConditionSummaryGrouping())
        self.assertEqual(
            rows,
            [
                self._row(
                    page="",
                    group_label="Area Two",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
                self._row(
                    page="",
                    group_label="Area One",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
                [
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "Total",
                    "2",
                    "EA",
                    "0",
                    "SF",
                    "0",
                    "CY",
                    "note a",
                ],
            ],
        )

    def test_quantity_cells_use_summary_plain_number_format(self):
        root = ConditionSummaryNode(
            kind=SUMMARY_NODE_ROOT,
            children=[
                ConditionSummaryNode(
                    kind=SUMMARY_NODE_CONDITION,
                    values=ConditionSummaryValues(
                        number="4",
                        name="Cond D",
                        type_name="Type D",
                        height_inches=6.25,
                        area="Area One",
                        quantity1=1504.4,
                        uom1=UOM_EACH,
                        quantity2=37.6,
                        uom2=UOM_SQUARE_FEET,
                        quantity3=-0.6,
                        uom3=UOM_CUBIC_YARDS,
                    ),
                )
            ],
        )
        rows = self.csv_service.to_csv_rows(root, ConditionSummaryGrouping())
        self.assertEqual(rows[0][8:14], ["1504", "EA", "38", "SF", "-1", "CY"])
        self.assertEqual(rows[0][6], "6.25000")

    def test_area_grouping_places_unassigned_last_but_page_grouping_keeps_page_order(
        self,
    ):
        self.takeoffs[0].area_uid = "a1"
        self.takeoffs[1].area_uid = ""
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_area=True)),
            [
                self._row(
                    page="",
                    group_label="Area One",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    area=None,
                    notes="note b",
                ),
                self._row(
                    page="",
                    group_label="(unassigned)",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    area=None,
                    notes="note a",
                ),
            ],
        )
        self.assertEqual(
            self._rows(ConditionSummaryGrouping(by_page=True, by_area=True)),
            [
                self._row(
                    page="Z-First.pdf",
                    group_label="Area One",
                    type_name="Type B",
                    number="1",
                    name="Cond B",
                    height="0",
                    notes="note b",
                ),
                self._row(
                    page="A-Second.pdf",
                    group_label="(unassigned)",
                    type_name="Type A",
                    number="2",
                    name="Cond A",
                    height="12.00000",
                    notes="note a",
                ),
            ],
        )

    def test_to_csv_text_starts_with_the_header_and_quotes_all_cells(self):
        text = self.csv_service.to_csv_text(
            self.summary_service.build_summary(
                conditions=self.conditions,
                folders=self.folders,
                takeoffs=self.takeoffs,
                pages=self.pages,
                areas=self.areas,
                project_name="Bid",
                grouping=ConditionSummaryGrouping(),
            ),
            ConditionSummaryGrouping(),
        )
        expected_rows = [
            [
                *("Folder", "Page", "Area", "Type", "No.", "Name", "Height (in)"),
                *(
                    "Area Total",
                    "Condition Quantity 1",
                    "UOM 1",
                    "Condition Quantity 2",
                    "UOM 2",
                ),
                *("Condition Quantity 3", "UOM 3", "Notes"),
            ],
            *self._rows(ConditionSummaryGrouping()),
        ]
        expected_text = "".join(
            ",".join('"' + cell.replace('"', '""') + '"' for cell in row) + "\r\n"
            for row in expected_rows
        )
        self.assertEqual(text, expected_text)
        self.assertEqual(list(csv.reader(io.StringIO(text))), expected_rows)

    def test_to_csv_text_preserves_quotes_in_condition_names(self):
        self.conditions["c1"].name = 'Cond "B"'
        self.conditions["c1"].notes = 'Notes, caf\u00e9\r\nSecond "line"'
        text = self.csv_service.to_csv_text(
            self.summary_service.build_summary(
                conditions=self.conditions,
                folders=self.folders,
                takeoffs=self.takeoffs,
                pages=self.pages,
                areas=self.areas,
                project_name="Bid",
                grouping=ConditionSummaryGrouping(),
            ),
            ConditionSummaryGrouping(),
        )
        parsed = list(csv.reader(io.StringIO(text)))
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[1][5], 'Cond "B"')
        self.assertEqual(parsed[1][-1], 'Notes, caf\u00e9\r\nSecond "line"')

    def test_export_current_summary_writes_selected_csv_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "summary.csv"
            result = self.csv_service.export_current_summary(
                ConditionSummaryGrouping(by_type=True),
                str(output),
            )
            self.assertEqual(
                result,
                ExportResultDto(
                    True,
                    page_count=1,
                    format_name=SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV,
                ),
            )
            with output.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(
                    list(csv.reader(handle))[1:],
                    self._rows(ConditionSummaryGrouping(by_type=True)),
                )
            self.assertEqual(self.project_read.calls, [("db.mdb", "bid")])

    def test_default_filename_uses_current_bid_with_empty_and_missing_fallback(self):
        self.project_data.bid.name = "Building One"
        self.assertEqual(
            self.csv_service.default_filename(), "Building One Summary.csv"
        )
        self.project_data.bid.name = ""
        self.assertEqual(self.csv_service.default_filename(), "Bid Summary.csv")
        self.project_data.bid.name = "  "
        self.assertEqual(self.csv_service.default_filename(), "Bid Summary.csv")
        self.project_data.bid = None
        self.assertEqual(self.csv_service.default_filename(), "Bid Summary.csv")
        self.assertEqual(self.project_read.calls, [])

    def test_the_proposed_file_name_has_no_forbidden_characters(self):
        self.project_data.bid.name = "Lot 1/2: Tower"
        self.assertEqual(
            self.csv_service.default_filename(), "Lot 1_2_ Tower Summary.csv"
        )

    def test_the_proposed_file_name_is_no_windows_device(self):
        self.project_data.bid.name = "NUL.2"
        self.assertEqual(self.csv_service.default_filename(), "NUL_.2 Summary.csv")

    def test_no_data_does_not_create_or_overwrite_destination(self):
        for missing_bid in (False, True):
            with (
                self.subTest(missing_bid=missing_bid),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                self.takeoffs.clear()
                self.project_read.calls.clear()
                if missing_bid:
                    self.project_data.bid_ref = None
                output = Path(temp_dir) / "summary.csv"
                for existing in (False, True):
                    if existing:
                        output.write_bytes(b"preserve existing export")
                    result = self.csv_service.export_current_summary(
                        ConditionSummaryGrouping(), str(output)
                    )
                    self.assertEqual(
                        result,
                        ExportResultDto(
                            False,
                            format_name=SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV,
                            error_message=SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
                            error_code=ExportErrorCode.NO_DATA,
                        ),
                    )
                    if existing:
                        self.assertEqual(
                            output.read_bytes(), b"preserve existing export"
                        )
                    else:
                        self.assertFalse(output.exists())
                self.assertEqual(
                    self.project_read.calls,
                    [] if missing_bid else [("db.mdb", "bid")] * 2,
                )

    def test_nonempty_folder_without_export_rows_is_no_data(self):
        empty = ConditionSummaryNode(
            kind=SUMMARY_NODE_ROOT,
            children=[ConditionSummaryNode(kind=SUMMARY_NODE_FOLDER, label="Empty")],
        )
        with (
            patch.object(self.summary_service, "build_summary", return_value=empty),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            output = Path(temp_dir) / "empty.csv"
            result = self.csv_service.export_current_summary(
                ConditionSummaryGrouping(), str(output)
            )
            self.assertEqual(
                result,
                ExportResultDto(
                    False,
                    format_name=SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV,
                    error_message=SUMMARY_CSV_EXPORT_SERVICE_MESSAGE_NO_SUMMARY_ROWS_ARE_AVAILABLE_TO,
                    error_code=ExportErrorCode.NO_DATA,
                ),
            )
            self.assertFalse(output.exists())

    def test_destination_failure_is_reported_and_retry_writes_complete_summary(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "missing" / "summary.csv"
            failed = self.csv_service.export_current_summary(
                ConditionSummaryGrouping(), str(output)
            )
            self.assertFalse(failed.success)
            self.assertEqual(failed.error_code, ExportErrorCode.WRITE_FAILED)
            self.assertEqual(
                failed.format_name, SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV
            )
            self.assertEqual(failed.page_count, 0)
            self.assertEqual(
                failed.error_message,
                "The file could not be written. The destination folder was not found. "
                "Choose another folder and try again.",
            )
            self.assertFalse(output.exists())
            output.parent.mkdir()
            succeeded = self.csv_service.export_current_summary(
                ConditionSummaryGrouping(), str(output)
            )
            self.assertEqual(
                succeeded,
                ExportResultDto(
                    True,
                    page_count=1,
                    format_name=SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV,
                ),
            )
            with output.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(
                    list(csv.reader(handle))[1:],
                    self._rows(ConditionSummaryGrouping()),
                )

    def test_invalid_quantity_returns_unexpected_without_overwriting_destination(self):
        invalid = ConditionSummaryNode(
            kind=SUMMARY_NODE_ROOT,
            children=[
                ConditionSummaryNode(
                    kind=SUMMARY_NODE_CONDITION,
                    values=ConditionSummaryValues(quantity1=float("nan")),
                )
            ],
        )
        with (
            patch.object(self.summary_service, "build_summary", return_value=invalid),
            tempfile.TemporaryDirectory() as temp_dir,
        ):
            output = Path(temp_dir) / "summary.csv"
            output.write_bytes(b"previous export")
            with self.assertLogs(
                "ost_visualizer.application.services.summary_csv_export_service",
                level="ERROR",
            ):
                result = self.csv_service.export_current_summary(
                    ConditionSummaryGrouping(), str(output)
                )
            self.assertFalse(result.success)
            self.assertEqual(result.error_code, ExportErrorCode.UNEXPECTED)
            self.assertEqual(
                result.format_name, SUMMARY_CSV_EXPORT_SERVICE_LABEL_SUMMARY_CSV
            )
            self.assertEqual(result.page_count, 0)
            self.assertEqual(
                result.error_message,
                EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
            )
            self.assertEqual(output.read_bytes(), b"previous export")

    def test_names_and_notes_are_written_as_utf_8(self):
        self.conditions["c1"].name = "caf\u00e9 \u00bd \u6f22"
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "summary.csv"
            self.csv_service.export_current_summary(
                ConditionSummaryGrouping(), str(output)
            )
            self.assertIn(b'"caf\xc3\xa9 \xc2\xbd \xe6\xbc\xa2"', output.read_bytes())

    def test_the_exported_file_follows_the_page_and_area_grouping(self):
        for grouping in (
            ConditionSummaryGrouping(by_page=True),
            ConditionSummaryGrouping(by_area=True),
            ConditionSummaryGrouping(by_page=True, by_area=True),
        ):
            with (
                self.subTest(grouping=grouping),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                output = Path(temp_dir) / "summary.csv"
                self.csv_service.export_current_summary(grouping, str(output))
                with output.open(encoding="utf-8-sig", newline="") as handle:
                    rows = list(csv.reader(handle))[1:]
                self.assertEqual(rows, self._rows(grouping))
                pages = {"Z-First.pdf", "A-Second.pdf"} if grouping.by_page else {""}
                self.assertEqual({row[1] for row in rows}, pages)

    def test_the_current_summary_uses_the_name_and_units_of_the_bid(self):
        self.project_data.bid.name = "Tower"
        for measure_base, height in ((0, "1' 0\""), (1, "304.8")):
            self.project_data.bid.measure_base = measure_base
            root = self.csv_service.build_current_summary(ConditionSummaryGrouping())
            heights = {}
            pending = [root]
            while pending:
                node = pending.pop()
                pending.extend(node.children)
                heights[node.condition_uid] = node.values.height
            with self.subTest(measure_base=measure_base):
                self.assertEqual(heights["c2"], height)
                self.assertEqual(
                    root.label,
                    CONDITION_SUMMARY_SERVICE_LABEL_CONDITIONS_PROJECT.format(
                        project_name="Tower"
                    ),
                )

    def test_two_areas_on_a_page_keep_every_quantity_and_unit(self):
        self.conditions.clear()
        self.conditions["slab"] = Condition(
            uid="slab",
            name="Slab",
            condition_type=Condition.TYPE_AREA,
            thickness=6.0,
            cdn_type_uid="type",
            cdn_type_name="Type A",
            folder_uid="level",
            calc_type1=CALC_AREA,
            calc_type2=CALC_AREA_PERIMETER,
            calc_type3=CALC_AREA_VOLUME,
            uom1=UOM_SQUARE_FEET,
            uom2=UOM_LINEAR_FEET,
            uom3=UOM_CUBIC_FEET,
            ref_no=7,
            notes="pour",
        )
        self.takeoffs[:] = [
            Takeoff(uid, "slab", "p1", area, position=[0, 0, w, 0, w, 120, 0, 120])
            for uid, area, w in (("t1", "a1", 120), ("t2", "a2", 240))
        ]
        rows = self._rows(ConditionSummaryGrouping(by_page=True))
        start = ["BLDG", "Z-First.pdf"]
        condition = ["Type A", "7", "Slab", "0", "(unassigned)"]
        self.assertCountEqual(
            rows[:-1],
            [
                [*start, area, *condition, *quantities, "pour"]
                for area, quantities in (
                    ("Area One", ["100", "SF", "40", "LF", "50", "CF"]),
                    ("Area Two", ["200", "SF", "60", "LF", "100", "CF"]),
                )
            ],
        )
        self.assertEqual(
            rows[-1],
            [*[""] * 7, "Total", "300", "SF", "100", "LF", "150", "CF", "pour"],
        )

    def test_small_heights_and_special_unit_codes(self):
        for height, unit, height_cell, unit_cell in (
            (0.75, -1, "0.75000", "IN"),
            (0.0, 0, "0", "EA"),
            (0.0, 1, "0", "IN"),
            (0.0, None, "0", ""),
        ):
            root = ConditionSummaryNode(
                kind=SUMMARY_NODE_ROOT,
                children=[
                    ConditionSummaryNode(
                        kind=SUMMARY_NODE_CONDITION,
                        values=ConditionSummaryValues(height_inches=height, uom1=unit),
                    )
                ],
            )
            with self.subTest(height=height, unit=unit):
                (row,) = self.csv_service.to_csv_rows(root, ConditionSummaryGrouping())
                self.assertEqual((row[6], row[9]), (height_cell, unit_cell))

    def _exported_rows(self, grouping, **options):
        return self._exported_table(grouping, **options)[1:]

    def _exported_table(self, grouping, **options):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "summary.csv"
            result = self.csv_service.export_current_summary(
                grouping, str(output), **options
            )
            self.assertTrue(result.success)
            with output.open(encoding="utf-8-sig", newline="") as handle:
                return list(csv.reader(handle))

    def test_the_file_starts_with_one_byte_order_mark(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "summary.csv"
            self.csv_service.export_current_summary(
                ConditionSummaryGrouping(), str(output)
            )
            content = output.read_bytes()
        self.assertTrue(content.startswith(b'\xef\xbb\xbf"Folder"'))
        self.assertEqual(content.count(b"\xef\xbb\xbf"), 1)

    def test_text_that_a_spreadsheet_reads_as_a_formula_is_neutralised(self):
        for mark in "=+-@":
            self.folders["building"].name = f"{mark}folder"
            self.pages[0].name = f"{mark}page"
            self.areas[1].name = f"{mark}area"
            self.conditions["c1"].cdn_type_name = f"{mark}type"
            self.conditions["c1"].name = f"{mark}name @T 5' 0\""
            self.conditions["c1"].notes = f"{mark}notes"
            with self.subTest(mark=mark):
                rows = self._exported_rows(
                    ConditionSummaryGrouping(by_page=True),
                    strip_condition_elevations=True,
                )
                self.assertEqual(
                    rows[0],
                    [
                        f"'{mark}folder",
                        f"'{mark}page",
                        f"'{mark}area",
                        f"'{mark}type",
                        "1",
                        f"'{mark}name",
                        "0",
                        "(unassigned)",
                        *["1", "EA", "0", "SF", "0", "CY"],
                        f"'{mark}notes",
                    ],
                )

    def test_a_formula_after_spaces_tabs_or_line_breaks_is_neutralised_too(self):
        for text in (" =a", "\t+a", "\n-a", "\r\n@a", " \t\r\n =a"):
            self.folders["building"].name = text
            self.pages[0].name = text
            self.areas[1].name = text
            self.conditions["c1"].cdn_type_name = text
            self.conditions["c1"].name = text
            self.conditions["c1"].notes = text
            with self.subTest(text=text):
                row = self._exported_rows(ConditionSummaryGrouping(by_page=True))[0]
                self.assertEqual([*row[:4], row[5], row[-1]], [f"'{text}"] * 6)

    def test_other_text_after_spaces_tabs_or_line_breaks_stays_the_same(self):
        for text in (" a=b", "\t1-2", "\r\nnote", " \t\n", " '=quoted"):
            self.conditions["c1"].notes = text
            with self.subTest(text=text):
                rows = self._exported_rows(ConditionSummaryGrouping())
                self.assertEqual(rows[0][-1], text)

    def test_other_text_and_negative_quantities_keep_their_exact_text(self):
        self.conditions["c1"].name = "a=b +1 -2 @T"
        self.conditions["c1"].notes = "'=quoted"
        self.assertEqual(
            [
                (row[5], row[-1])
                for row in self._exported_rows(ConditionSummaryGrouping())
            ],
            [("a=b +1 -2 @T", "'=quoted"), ("Cond A", "note a")],
        )
        root = ConditionSummaryNode(
            kind=SUMMARY_NODE_ROOT,
            children=[
                ConditionSummaryNode(
                    kind=SUMMARY_NODE_CONDITION,
                    values=ConditionSummaryValues(quantity1=-3.0, uom1=UOM_EACH),
                )
            ],
        )
        (row,) = self.csv_service.to_csv_rows(root, ConditionSummaryGrouping())
        self.assertEqual(row[8:10], ["-3", "EA"])

    def test_heights_are_plain_numbers_and_the_header_names_the_unit_of_the_bid(self):
        for measure_base, title, sign, height in (
            (0, "Height (in)", 1, "12.00000"),
            (1, "Height (mm)", 1, "304.80000"),
            (0, "Height (in)", -1, "-12.00000"),
            (1, "Height (mm)", -1, "-304.80000"),
        ):
            self.project_data.bid.measure_base = measure_base
            self.conditions["c2"].height = sign * 12.0
            with self.subTest(title=title, height=height):
                table = self._exported_table(ConditionSummaryGrouping())
                self.assertEqual([row[6] for row in table], [title, "0", height])

    def test_the_header_has_one_title_for_every_column_of_every_grouping(self):
        for levels in itertools.product((False, True), repeat=3):
            grouping = ConditionSummaryGrouping(*levels)
            with self.subTest(grouping=grouping):
                header, *rows = self._exported_table(grouping)
                self.assertEqual({len(row) for row in rows}, {len(header)})
                self.assertEqual(
                    "Area Total" in header, grouping.by_page or not grouping.by_area
                )
                self.assertEqual(header[-7], "Condition Quantity 1")

    def test_areas_follow_the_order_of_the_summary_in_every_type(self):
        self.areas.insert(
            0,
            BidArea(
                uid="a3", bid_uid="bid", parent_uid="", name="Area Three", sequence=3
            ),
        )
        self.folders["annex"] = BidConditionFolder(uid="annex", name="ANNEX")
        self.conditions["c3"] = self._condition(
            "c3", ref_no=4, name="Cond C", type_name="Type B", height=0.0, notes=""
        )
        self.conditions["c3"].folder_uid = "annex"
        self.takeoffs[:] = [
            Takeoff(uid=f"t{index}", condition_uid=uid, page_uid="p1", area_uid=area)
            for index, (uid, area) in enumerate(
                (
                    ("c2", ""),
                    ("c2", "a3"),
                    ("c1", "a3"),
                    ("c1", "a2"),
                    ("c1", ""),
                    ("c1", "a1"),
                    ("c3", "a3"),
                )
            )
        ]
        rows = self._exported_rows(ConditionSummaryGrouping(by_type=True, by_area=True))
        self.assertEqual(
            [(row[0], row[3], row[2]) for row in rows],
            [
                ("BLDG", "Type A", "Area Three"),
                ("BLDG", "Type A", "(unassigned)"),
                ("BLDG", "Type B", "Area One"),
                ("BLDG", "Type B", "Area Two"),
                ("ANNEX", "Type B", "Area Three"),
                ("BLDG", "Type B", "Area Three"),
                ("BLDG", "Type B", "(unassigned)"),
            ],
        )

    def _summary_areas(self, grouping):
        areas = []
        pending = [(self.csv_service.build_current_summary(grouping), "")]
        while pending:
            node, area = pending.pop(0)
            if node.group_level == SUMMARY_GROUP_AREA:
                area = node.label
            if node.kind == SUMMARY_NODE_CONDITION:
                areas.append((node.values.name, area))
            pending[:0] = [(child, area) for child in node.children]
        return areas

    def test_every_area_grouping_follows_the_area_order_of_the_summary(self):
        self.areas[:] = [
            BidArea(uid=uid, bid_uid="bid", parent_uid="", name=name, sequence=sequence)
            for uid, name, sequence in (
                ("a6", "Twin", 4),
                ("a5", "Beta", 3),
                ("a4", "zed", 0),
                ("a3", None, 1),
                ("a2", "Middle", None),
                ("a1", "Alpha", 0),
                ("a0", "Twin", 2),
            )
        ]
        self.takeoffs[:] = [
            Takeoff("t1", "c2", "p1", "a4"),
            *(
                Takeoff(f"u{area}", "c1", "p1", area)
                for area in ("a6", "gone", "", "a5", "a4", "a3", "a2", "a1", "a0")
            ),
        ]
        order = ["Alpha", "Middle", "zed", "(unassigned)", "Twin", "Beta", "Twin"]
        for by_page, by_type in ((False, False), (True, False), (False, True)):
            grouping = ConditionSummaryGrouping(
                by_page=by_page, by_type=by_type, by_area=True
            )
            with self.subTest(grouping=grouping):
                rows = [(row[5], row[2]) for row in self._exported_rows(grouping)]
                self.assertEqual(
                    [area for name, area in rows if name == "Cond B"],
                    [*order, "(unassigned)", "(unassigned)"],
                )
                self.assertEqual(rows, self._summary_areas(grouping))

    def test_an_area_first_used_in_a_later_folder_keeps_its_position(self):
        self.folders["annex"] = BidConditionFolder(uid="annex", name="ANNEX")
        self.conditions["c1"].folder_uid = "annex"
        self.conditions["c1"].cdn_type_name = "Type A"
        self.takeoffs[:] = [
            Takeoff("t1", "c1", "p1", "a2"),
            Takeoff("t2", "c2", "p1", "a2"),
            Takeoff("t3", "c2", "p1", "a1"),
        ]
        for by_page, by_type in ((False, False), (True, False), (False, True)):
            grouping = ConditionSummaryGrouping(
                by_page=by_page, by_type=by_type, by_area=True
            )
            with self.subTest(grouping=grouping):
                self.assertEqual(
                    [(row[0], row[2]) for row in self._exported_rows(grouping)],
                    [
                        ("BLDG", "Area One"),
                        ("ANNEX", "Area Two"),
                        ("BLDG", "Area Two"),
                    ],
                )

    def test_every_page_grouping_follows_the_page_order_of_the_summary(self):
        self.folders["annex"] = BidConditionFolder(uid="annex", name="ANNEX")
        self.conditions["c1"].folder_uid = "annex"
        self.conditions["c2"].cdn_type_name = "Type B"
        self.pages[:] = [
            Page(uid="p5", name="Twin", sequence=5),
            Page(uid="p4", name="Beta", sequence=4),
            Page(uid="p3", name="", sequence=3),
            Page(uid="p2", name="Twin", sequence=2),
            Page(uid="p1", name="Zeta", sequence=1),
            Page(uid="p0", name="alpha", sequence=1),
        ]
        self.takeoffs[:] = [
            Takeoff("t1", "c1", "p4", "a1"),
            Takeoff("t2", "c1", "p5", "a1"),
            *(
                Takeoff(f"u{page}", "c2", page, "a1")
                for page in ("", "p5", "p4", "p3", "p2", "p1", "p0")
            ),
        ]
        annex = ["Beta", "Twin"]
        building = [
            *("alpha", "Zeta", "Twin", "Page p3", "Beta", "Twin"),
            "Items Without Page",
        ]
        for by_type, by_area in ((False, False), (False, True), (True, False)):
            grouping = ConditionSummaryGrouping(
                by_page=True, by_type=by_type, by_area=by_area
            )
            with self.subTest(grouping=grouping):
                rows = [(row[0], row[1]) for row in self._exported_rows(grouping)]
                self.assertEqual(
                    [page for folder, page in rows if folder == "BLDG"], building
                )
                self.assertEqual(
                    [page for folder, page in rows if folder == "ANNEX"], annex
                )
                root = self.csv_service.build_current_summary(grouping)
                self.assertEqual(self._summary_pages(root), [*annex, *building])

    def _summary_pages(self, node):
        if node.group_level == SUMMARY_GROUP_PAGE:
            return [node.label]
        return [page for child in node.children for page in self._summary_pages(child)]

    def test_types_and_areas_are_sorted_without_regard_to_case(self):
        self.conditions["c1"].cdn_type_name = "Zone"
        self.conditions["c2"].cdn_type_name = "annex"
        self.areas[0].name = "Zone"
        self.areas[1].name = "annex"
        self.areas[1].sequence = 1
        self.takeoffs[:] = [
            Takeoff("t1", "c1", "p1", "a1"),
            Takeoff("t2", "c2", "p1", "a2"),
        ]
        for grouping, column in (
            (ConditionSummaryGrouping(by_type=True), 3),
            (ConditionSummaryGrouping(by_area=True), 2),
        ):
            with self.subTest(grouping=grouping):
                rows = self._exported_rows(grouping)
                self.assertEqual([row[column] for row in rows], ["annex", "Zone"])

    def test_two_types_with_the_same_name_form_one_block(self):
        self.conditions["c1"].cdn_type_uid = "t1"
        self.conditions["c2"].cdn_type_uid = "t2"
        self.conditions["c1"].cdn_type_name = "Twin"
        self.conditions["c2"].cdn_type_name = "Twin"
        self.takeoffs[:] = [
            Takeoff(f"{condition}{area}", condition, "p1", area)
            for condition in ("c1", "c2")
            for area in ("a1", "a2")
        ]
        rows = self._exported_rows(ConditionSummaryGrouping(by_type=True, by_area=True))
        self.assertEqual(
            [(row[3], row[2], row[5]) for row in rows],
            [
                ("Twin", "Area One", "Cond B"),
                ("Twin", "Area One", "Cond A"),
                ("Twin", "Area Two", "Cond B"),
                ("Twin", "Area Two", "Cond A"),
            ],
        )

    def test_rows_of_several_folders_are_sorted_by_the_grouping(self):
        self.folders["annex"] = BidConditionFolder(uid="annex", name="ANNEX")
        self.conditions["c0"] = self._condition(
            "c0", ref_no=5, name="Cond 0", type_name="Type A", height=0.0, notes=""
        )
        self.conditions["c0"].folder_uid = ""
        self.conditions["c1"].folder_uid = "annex"
        self.conditions["c2"].folder_uid = "annex"
        self.conditions["c3"] = self._condition(
            "c3", ref_no=4, name="Cond C", type_name="Type B", height=0.0, notes=""
        )
        self.takeoffs[:] = [
            Takeoff("t1", "c1", "p1", "a2"),
            Takeoff("t2", "c2", "p2", "a1"),
            Takeoff("t3", "c3", "p1", "a1"),
            Takeoff("t4", "c0", "p1", "a2"),
        ]
        names = {"c1": "Cond B", "c2": "Cond A", "c3": "Cond C", "c0": "Cond 0"}
        for levels, order in (
            ((), ("c1", "c2", "c3", "c0")),
            (("by_page",), ("c1", "c3", "c0", "c2")),
            (("by_type",), ("c2", "c0", "c1", "c3")),
            (("by_area",), ("c2", "c3", "c1", "c0")),
            (("by_page", "by_type"), ("c0", "c2", "c1", "c3")),
            (("by_page", "by_area"), ("c3", "c1", "c0", "c2")),
            (("by_type", "by_area"), ("c2", "c0", "c3", "c1")),
        ):
            with self.subTest(levels=levels):
                grouping = ConditionSummaryGrouping(**dict.fromkeys(levels, True))
                rows = self._exported_rows(grouping)
                self.assertEqual(
                    [row[5] for row in rows], [names[uid] for uid in order]
                )
                self.assertEqual(
                    {row[5]: row[0] for row in rows},
                    {
                        "Cond B": "ANNEX",
                        "Cond A": "ANNEX",
                        "Cond C": "BLDG",
                        "Cond 0": "",
                    },
                )

    def test_a_missing_or_unnamed_bid_still_gives_a_summary(self):
        for bid in (None, Bid(uid="bid", name="", measure_base=False)):
            self.project_data.bid = bid
            with self.subTest(bid=bid):
                root = self.csv_service.build_current_summary(
                    ConditionSummaryGrouping()
                )
                self.assertEqual(root.label, "Conditions")
                rows = self._exported_rows(ConditionSummaryGrouping())
                self.assertEqual([row[6] for row in rows], ["0", "12.00000"])

    def test_unreadable_areas_still_give_a_summary_without_area_names(self):
        for by_area, names in (
            (False, ["Cond B", "Cond A"]),
            (True, ["Cond A", "Cond B"]),
        ):
            grouping = ConditionSummaryGrouping(by_area=by_area)
            for areas in ([], None):
                with (
                    self.subTest(by_area=by_area, areas=areas),
                    patch.object(
                        self.project_read, "get_bid_areas", return_value=areas
                    ),
                ):
                    self.assertEqual(
                        [(row[5], row[2]) for row in self._exported_rows(grouping)],
                        [(name, "(unassigned)") for name in names],
                    )

    def test_no_summary_is_built_without_a_current_bid(self):
        self.project_data.bid_ref = None
        self.assertIsNone(
            self.csv_service.build_current_summary(ConditionSummaryGrouping())
        )


class SummaryCsvTargetFileTests(unittest.TestCase):
    def setUp(self):
        condition = Condition(
            uid="c1", name="Wall", condition_type=Condition.TYPE_COUNT, ref_no=1
        )
        takeoff = Takeoff(uid="t1", condition_uid="c1", page_uid="p1")
        self.csv_service = SummaryCsvExportService(
            _ProjectData({"c1": condition}, {}, [takeoff], [Page(uid="p1", name="P")]),
            _ProjectRead([]),
        )
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.output = self.folder / "summary.csv"
        self.output.write_bytes(b"previous export")

    def _export(self):
        return self.csv_service.export_current_summary(
            ConditionSummaryGrouping(), str(self.output)
        )

    def _assert_the_old_file_survived(self, result, message):
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
        self.assertEqual(result.format_name, "Summary CSV")
        self.assertEqual(result.error_message, message)
        self.assertEqual(self.output.read_bytes(), b"previous export")
        self.assertEqual(os.listdir(self.folder), ["summary.csv"])

    def _assert_exported(self, result):
        self.assertTrue(result.success)
        self.assertIn(b'"Wall"', self.output.read_bytes())
        self.assertEqual(os.listdir(self.folder), ["summary.csv"])

    def test_a_complete_export_replaces_the_old_file_and_leaves_nothing_else(self):
        self._assert_exported(self._export())

    def test_a_file_in_use_keeps_its_content_after_a_short_wait(self):
        for sharing in (SHARE_NOTHING, SHARE_READING):
            with self.subTest(sharing=sharing):
                program = OtherProgram(self.output, sharing)
                self.addCleanup(program.let_go)
                with (
                    patch.object(service_module.time, "sleep") as sleep,
                    self.assertLogs(service_module.logger, "ERROR"),
                ):
                    result = self._export()
                program.let_go()
                self._assert_the_old_file_survived(result, _NOT_REPLACED)
                waits = [call.args[0] for call in sleep.call_args_list]
                self.assertTrue(waits)
                self.assertLessEqual(round(sum(waits), 3), 0.24)

    def test_a_file_that_is_freed_during_the_wait_is_replaced(self):
        program = OtherProgram(self.output)
        self.addCleanup(program.let_go)
        with patch.object(
            service_module.time, "sleep", side_effect=lambda _seconds: program.let_go()
        ) as sleep:
            result = self._export()
        self.assertEqual(sleep.call_count, 1)
        self._assert_exported(result)

    def test_a_full_disk_in_the_middle_of_the_write_keeps_the_old_file(self):
        sizes = []

        def disk_full(descriptor):
            sizes.append(os.fstat(descriptor).st_size)
            raise OSError(0, "disk full", None, 112)

        with (
            patch.object(service_module.os, "fsync", side_effect=disk_full),
            self.assertLogs(service_module.logger, "ERROR"),
        ):
            result = self._export()
        self.assertGreater(sizes[0], 0)
        self._assert_the_old_file_survived(
            result,
            "The file could not be written. There is not enough space on the disk. "
            "Free up space and try again.",
        )

    def test_a_lost_network_share_is_named_at_once_and_keeps_the_old_file(self):
        with (
            patch.object(
                service_module.os, "replace", side_effect=OSError(0, "gone", None, 64)
            ),
            patch.object(service_module.time, "sleep") as sleep,
            self.assertLogs(service_module.logger, "ERROR"),
        ):
            result = self._export()
        sleep.assert_not_called()
        self._assert_the_old_file_survived(
            result,
            "The file could not be written. The network location is not available. "
            "Check the network connection and try again.",
        )

    def test_a_folder_that_takes_no_new_files_keeps_the_old_file(self):
        with (
            no_new_files(self, self.folder),
            self.assertLogs(service_module.logger, "ERROR"),
        ):
            result = self._export()
        self._assert_the_old_file_survived(result, _ACCESS_DENIED)

    def test_the_new_file_is_prepared_in_the_folder_of_the_target(self):
        with patch.object(
            service_module.os, "replace", side_effect=os.replace
        ) as replace:
            self._assert_exported(self._export())
        source, target = replace.call_args.args
        self.assertEqual(Path(source).parent.resolve(), self.folder.resolve())
        self.assertEqual(target, str(self.output))

    def test_a_read_only_target_keeps_its_content(self):
        self.output.chmod(0o444)
        self.addCleanup(self.output.chmod, 0o666)
        with (
            patch.object(service_module.time, "sleep"),
            self.assertLogs(service_module.logger, "ERROR"),
        ):
            result = self._export()
        self._assert_the_old_file_survived(result, _NOT_REPLACED)

    def test_a_long_file_name_can_still_be_written(self):
        self.output.unlink()
        self.output = self.folder / f"{'n' * 230}.csv"
        result = self._export()
        self.assertTrue(result.success)
        self.assertEqual(os.listdir(self.folder), [self.output.name])


class SummaryCsvDropElevationTests(unittest.TestCase):
    NAME_CELL = 5

    def setUp(self):
        self.summary_service = ConditionSummaryService()
        self.folders = {
            "level": BidConditionFolder(uid="level", name="Level @T 9' 0\""),
        }
        self.conditions = {
            "c1": self._condition("c1", 1, "Wall @T 5' 0\""),
            "c2": self._condition("c2", 2, "Wall @B 2&apos; 0&quot;"),
            "c3": self._condition("c3", 3, "Slab @T 1' 0\""),
            "c4": self._condition("c4", 4, "Plain"),
            "c5": self._condition("c5", 5, "Meeting @T later"),
        }
        self.pages = [Page(uid="p1", name="Page 1", sequence=1)]
        self.areas = [
            BidArea(uid="a1", bid_uid="bid", parent_uid="", name="Area", sequence=1)
        ]
        self.takeoffs = [
            Takeoff(uid=f"t{index}", condition_uid=uid, page_uid="p1", area_uid="a1")
            for index, uid in enumerate(self.conditions, start=1)
        ]
        self.project_data = _ProjectData(
            self.conditions, self.folders, self.takeoffs, self.pages
        )
        self.csv_service = SummaryCsvExportService(
            self.project_data, _ProjectRead(self.areas), self.summary_service
        )
        self.original = {
            uid: (condition.name, condition.z_value, condition.is_top)
            for uid, condition in self.conditions.items()
        }

    @staticmethod
    def _condition(uid, ref_no, name):
        return Condition(
            uid=uid,
            name=name,
            condition_type=Condition.TYPE_COUNT,
            cdn_type_uid="type",
            cdn_type_name="Type",
            folder_uid="level",
            uom1=UOM_EACH,
            calc_type1=CALC_COUNT,
            uom2=UOM_SQUARE_FEET,
            uom3=UOM_CUBIC_YARDS,
            ref_no=ref_no,
            z_value=60.0,
            is_top=True,
        )

    def _write(self, grouping, **options):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "summary.csv"
            result = self.csv_service.export_current_summary(
                grouping, str(output), **options
            )
            with output.open(encoding="utf-8-sig", newline="") as handle:
                return result, list(csv.reader(handle))[1:]

    def _names(self, rows):
        return [row[self.NAME_CELL] for row in rows]

    def test_default_keeps_every_name_exactly_as_stored(self):
        result, rows = self._write(ConditionSummaryGrouping())
        self.assertTrue(result.success)
        self.assertEqual(
            sorted(self._names(rows)),
            sorted(condition.name for condition in self.conditions.values()),
        )
        self.assertEqual(result.elevation_name_collisions, ())

    def test_option_off_explicitly_matches_the_default(self):
        _, default_rows = self._write(ConditionSummaryGrouping())
        _, off_rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=False
        )
        self.assertEqual(default_rows, off_rows)

    def test_option_on_writes_names_without_elevations(self):
        result, rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.assertTrue(result.success)
        self.assertEqual(
            sorted(self._names(rows)),
            ["Meeting @T later", "Plain", "Slab", "Wall", "Wall"],
        )

    def test_every_other_cell_is_unchanged_by_the_option(self):
        _, off_rows = self._write(ConditionSummaryGrouping())
        _, on_rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.assertEqual(len(on_rows), len(off_rows))
        for off, on in zip(off_rows, on_rows, strict=False):
            without_name_off = off[: self.NAME_CELL] + off[self.NAME_CELL + 1 :]
            without_name_on = on[: self.NAME_CELL] + on[self.NAME_CELL + 1 :]
            self.assertEqual(without_name_on, without_name_off)

    def test_folder_names_keep_their_text_even_when_it_looks_like_an_elevation(self):
        _, rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.assertTrue(all(row[0] == "Level @T 9' 0\"" for row in rows))

    def test_every_grouping_strips_every_row_kind(self):
        for grouping in (
            ConditionSummaryGrouping(),
            ConditionSummaryGrouping(by_type=True),
            ConditionSummaryGrouping(by_page=True),
            ConditionSummaryGrouping(by_area=True),
            ConditionSummaryGrouping(by_page=True, by_area=True),
            ConditionSummaryGrouping(by_type=True, by_page=True, by_area=True),
        ):
            with self.subTest(grouping=grouping):
                _, rows = self._write(grouping, strip_condition_elevations=True)
                for name in self._names(rows):
                    self.assertNotIn(" @B", name)
                    self.assertNotIn("&apos;", name)
                    self.assertNotIn(" @T 5", name)

    def test_colliding_conditions_stay_separate_rows_and_are_reported(self):
        result, rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        walls = [row for row in rows if row[self.NAME_CELL] == "Wall"]
        self.assertEqual(len(walls), 2)
        self.assertEqual({row[4] for row in walls}, {"1", "2"})
        self.assertEqual(result.elevation_name_collisions, (("Wall", 2),))

    def test_colliding_conditions_with_the_same_number_are_all_counted(self):
        self.conditions["c2"].ref_no = 1
        result, _rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.assertEqual(result.elevation_name_collisions, (("Wall", 2),))

    def test_no_collision_is_reported_when_names_stay_distinct(self):
        del self.conditions["c2"]
        self.takeoffs[:] = [t for t in self.takeoffs if t.condition_uid != "c2"]
        result, _rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.assertEqual(result.elevation_name_collisions, ())

    def test_collisions_are_not_reported_when_the_option_is_off(self):
        result, _rows = self._write(ConditionSummaryGrouping())
        self.assertEqual(result.elevation_name_collisions, ())

    def test_conditions_without_takeoffs_do_not_cause_collisions(self):
        self.conditions["unused"] = self._condition("unused", 9, "Slab @B 3' 0\"")
        result, _rows = self._write(
            ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.assertEqual(result.elevation_name_collisions, (("Wall", 2),))

    def test_source_conditions_and_the_summary_tree_are_never_modified(self):
        root = self.csv_service.build_current_summary(ConditionSummaryGrouping())
        before = repr(root)
        self.csv_service.to_csv_rows(
            root, ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self.csv_service.to_csv_text(
            root, ConditionSummaryGrouping(), strip_condition_elevations=True
        )
        self._write(ConditionSummaryGrouping(), strip_condition_elevations=True)
        self.assertEqual(repr(root), before)
        self.assertEqual(
            {uid: (c.name, c.z_value, c.is_top) for uid, c in self.conditions.items()},
            self.original,
        )

    def test_only_condition_nodes_count_and_each_condition_counts_once(self):
        def values(name):
            return ConditionSummaryValues(name=name)

        root = ConditionSummaryNode(
            kind=SUMMARY_NODE_ROOT,
            values=values("Wall @B 1' 0\""),
            children=[
                ConditionSummaryNode(
                    kind=SUMMARY_NODE_FOLDER,
                    label="F",
                    values=values("Wall @T 2' 0\""),
                    children=[
                        ConditionSummaryNode(
                            kind=SUMMARY_NODE_CONDITION,
                            condition_uid="c1",
                            values=values("Wall @T 5' 0\""),
                        ),
                        ConditionSummaryNode(
                            kind=SUMMARY_NODE_CONDITION,
                            condition_uid="c1",
                            values=values("Wall @T 5' 0\""),
                        ),
                    ],
                )
            ],
        )
        self.assertEqual(
            SummaryCsvExportService._condition_names(root), ["Wall @T 5' 0\""]
        )

    def test_no_data_result_carries_no_collisions(self):
        self.takeoffs[:] = []
        result, _rows = (
            self.csv_service.export_current_summary(
                ConditionSummaryGrouping(),
                str(Path(tempfile.gettempdir()) / "ost-no-data.csv"),
                strip_condition_elevations=True,
            ),
            None,
        )
        self.assertFalse(result.success)
        self.assertEqual(result.elevation_name_collisions, ())


if __name__ == "__main__":
    unittest.main()
