import logging
import threading
import unittest
from copy import deepcopy
from dataclasses import asdict, replace
from typing import ClassVar
from unittest.mock import Mock

from ost_visualizer.application.dtos.condition_summary_dtos import (
    SUMMARY_GROUP_AREA,
    SUMMARY_GROUP_PAGE,
    SUMMARY_GROUP_TYPE,
    SUMMARY_MULTI_AREA_TOTAL_LABEL,
    SUMMARY_NODE_AREA_DETAIL,
    SUMMARY_NODE_CONDITION,
    SUMMARY_NODE_FOLDER,
    SUMMARY_NODE_GROUP,
    SUMMARY_NODE_MULTI_AREA_TOTAL,
)
from ost_visualizer.application.dtos.pdf_metadata_dtos import (
    PdfPageInfoDto,
    PdfTextRunDto,
    PdfVectorSegmentDto,
)
from ost_visualizer.application.services.mcp_read_service import (
    McpDatabaseRef,
    McpReadError,
    McpReadService,
)
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.file_results import BidLoadResult, FileLoadResult
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo,
    HierarchyData,
    HierarchyFileEntry,
    HierarchyProjectInfo,
)
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.uom_service import (
    CALC_AREA,
    CALC_AREA_PERIMETER,
    CALC_AREA_VOLUME,
    CALC_COUNT,
    CALC_LINEAR_LENGTH,
    CALC_VOLUME,
    UOM_CUBIC_FEET,
    UOM_EACH,
    UOM_LINEAR_FEET,
    UOM_SQUARE_FEET,
    UOM_SQUARE_INCHES,
)
from ost_visualizer.infrastructure.persistence.repositories.file_project_repository import (
    FileProjectRepository,
)
from ost_visualizer.shared.texts import (
    CONDITION_SUMMARY_SERVICE_LABEL_CONDITIONS_PROJECT,
    MCP_READ_SERVICE_MESSAGE_NO_PAGES_ARE_SELECTED_FOR_THE,
    MCP_READ_SERVICE_MESSAGE_NO_TAKEOFFS_ARE_SELECTED_IN_THE,
    MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTED_PAGE_IDS_WERE,
    MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTED_TAKEOFF_IDS_WERE,
    MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTION_CONTAINS_UNIQUE_PAGE,
    MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTION_CONTAINS_UNIQUE_TAKEOFF,
)


def _unexpected_database_path(file_path) -> AssertionError:
    return AssertionError(f"Unexpected database path: {file_path}")


def _unexpected_bid_database_path(file_path) -> AssertionError:
    return AssertionError(f"Unexpected Bid database path: {file_path}")


def _unexpected_pdf_page_index(file_path, page_index) -> AssertionError:
    return AssertionError(f"Unexpected PDF page index: {file_path}/{page_index}")


class FakeProjectRepository:
    def __init__(self):
        self.file_path = r"C:\jobs\private\demo.mdb"
        self.calls = []
        self.hierarchy = HierarchyData(
            loaded_files=[
                HierarchyFileEntry(
                    file_path=self.file_path,
                    display_name="Demo",
                    bid_projects={
                        "project-1": HierarchyProjectInfo(
                            name="Project One",
                            bids=[
                                HierarchyBidInfo(
                                    uid="bid-1",
                                    name="Bid One",
                                    page_count=2,
                                    condition_count=2,
                                )
                            ],
                        )
                    },
                )
            ]
        )
        visible = Condition(
            uid="cond-1",
            name="Visible Count",
            condition_type=Condition.TYPE_COUNT,
            calc_type1=CALC_COUNT,
            uom1=UOM_EACH,
            ref_no=1,
            layer_uid="layer-1",
            cdn_type_uid="type-a",
            cdn_type_name="Type A",
            folder_uid="folder-1",
            height=12.0,
            notes="Visible notes",
        )
        hidden = Condition(
            uid="cond-2",
            name="Hidden Count",
            condition_type=Condition.TYPE_COUNT,
            calc_type1=CALC_COUNT,
            uom1=UOM_EACH,
            ref_no=2,
            layer_visible=False,
            layer_uid="layer-2",
            cdn_type_uid="type-b",
            cdn_type_name="Type B",
        )
        unused = Condition(
            uid="cond-3",
            name="Unused Linear",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=3,
            layer_uid="layer-1",
            cdn_type_uid="type-a",
            cdn_type_name="Type A",
            folder_uid="folder-1",
        )
        page1 = Page(
            uid="page-1",
            name="A101",
            sheet_no="S-101",
            sequence=10,
            image_path=r"C:\plans\A101.pdf",
            overlay_image_path=r"C:\plans\A101-overlay.pdf",
            overlay_offset_x=1.5,
            overlay_offset_y=2.5,
            overlay_rotation=0.25,
            deskew_rotation_overlay=0.5,
            overlay_rect=(0.0, 0.0, 306.0, 396.0),
            image_show_mode=2,
            page_index=0,
        )
        page2 = Page(
            uid="page-2",
            name="A102",
            sheet_no="S-102",
            sequence=20,
            image_path=r"C:\plans\A102.pdf",
            page_index=1,
        )
        page3 = Page(
            uid="page-3",
            name="A103",
            sheet_no="S-103",
            sequence=30,
            image_path=r"C:\plans\A103.pdf",
            page_index=2,
        )
        t1 = Takeoff(
            uid="takeoff-1",
            condition_uid="cond-1",
            page_uid="page-1",
            area_uid="area-1",
            position=[1.0, 2.0],
        )
        t2 = Takeoff(
            uid="takeoff-2",
            condition_uid="cond-1",
            page_uid="page-1",
            area_uid="area-1",
            position=[3.0, 4.0],
        )
        t3 = Takeoff(
            uid="takeoff-hidden",
            condition_uid="cond-2",
            page_uid="page-2",
            area_uid="0",
            position=[5.0, 6.0],
        )
        page1.takeoffs = [t1, t2]
        page2.takeoffs = [t3]
        self.bid_data = BidLoadResult(
            bid_conditions={"cond-1": visible, "cond-2": hidden, "cond-3": unused},
            bid_condition_folders={
                "folder-1": BidConditionFolder(
                    uid="folder-1", bid_uid="bid-1", name="Foundation"
                )
            },
            bid_takeoffs=[t1, t2, t3],
            bid_areas={
                "area-1": BidArea(
                    uid="area-1",
                    bid_uid="bid-1",
                    parent_uid="",
                    name="Level One Deck",
                    sequence=1,
                    guid="{AREA-1}",
                ),
                "area-2": BidArea(
                    uid="area-2",
                    bid_uid="bid-1",
                    parent_uid="area-1",
                    name="Nested Area",
                    sequence=2,
                    guid="{AREA-2}",
                ),
            },
            bid_layers=[
                BidLayer(
                    uid="layer-1",
                    bid_uid="bid-1",
                    name="Takeoff",
                    show=True,
                    sequence=1,
                ),
                BidLayer(
                    uid="layer-2",
                    bid_uid="bid-1",
                    name="Hidden",
                    show=False,
                    sequence=2,
                    is_locked=True,
                ),
            ],
            bid_annotations=[
                BidAnnotation(
                    uid="text-1",
                    annotation_type="text",
                    page_uid="page-1",
                    layer_uid="layer-1",
                    position=[15.0, 25.0, 40.0, 10.0, 0.0],
                    properties={
                        "Text": (
                            "Private owner note with a deliberately long markup text "
                            "body that should be summarized without returning the full "
                            "annotation contents"
                        )
                    },
                ),
                BidAnnotation(
                    uid="dimension-1",
                    annotation_type="dimension",
                    page_uid="page-1",
                    position=[0.0, 0.0, 3.0, 4.0],
                    properties={"BidTakeoffFromUID": "takeoff-1"},
                ),
                BidAnnotation(
                    uid="view-1",
                    annotation_type="namedview",
                    page_uid="page-1",
                    position=[0.0, 0.0, 10.0, 0.0, 10.0, 5.0, 0.0, 5.0],
                    properties={"Text": "Lobby Detail"},
                ),
                BidAnnotation(
                    uid="hotlink-1",
                    annotation_type="hotlink",
                    page_uid="page-2",
                    layer_uid="layer-1",
                    properties={"BidPageViewUID": "view-1"},
                ),
            ],
            pages={"page-1": page1, "page-2": page2, "page-3": page3},
            selected_page_uid="page-2",
        )
        self.bid_data_by_uid = {"bid-1": self.bid_data}

    def load_file(self, file_path):
        self.calls.append(("load_file", file_path))
        if file_path != self.file_path:
            raise _unexpected_database_path(file_path)
        return FileLoadResult(success=True, hierarchy=self.hierarchy)

    def reload_database(self, file_path=None, *, close_connections=True):
        self.calls.append(("reload_database", file_path))
        return FileLoadResult(success=True, hierarchy=self.hierarchy)

    def load_bid(self, bid_uid, file_path=None):
        self.calls.append(("load_bid", bid_uid, file_path))
        if file_path != self.file_path:
            raise _unexpected_bid_database_path(file_path)
        return self.bid_data_by_uid.get(bid_uid, BidLoadResult())


class FakePdfMetadataProvider:
    def __init__(self):
        self.calls = []

    def _record(self, operation, file_path, page_index):
        expected_indexes = {
            r"C:\plans\A101.pdf": 0,
            r"C:\plans\A102.pdf": 1,
            r"C:\plans\A103.pdf": 2,
            r"C:\plans\A101-overlay.pdf": 0,
        }
        if expected_indexes[file_path] != page_index:
            raise _unexpected_pdf_page_index(file_path, page_index)
        self.calls.append((operation, file_path, page_index))

    def get_page_info(self, file_path, page_index):
        self._record("info", file_path, page_index)
        if file_path.endswith("A101-overlay.pdf"):
            return PdfPageInfoDto(
                status="ok",
                page_count=1,
                effective_width_pts=300.0,
                effective_height_pts=200.0,
                media_width_pts=300.0,
                media_height_pts=200.0,
                crop_width_pts=300.0,
                crop_height_pts=200.0,
                intrinsic_rotation=90,
            )
        if file_path.endswith(".pdf"):
            return PdfPageInfoDto(
                status="ok",
                page_count=3,
                effective_width_pts=612.0,
                effective_height_pts=792.0,
                media_width_pts=612.0,
                media_height_pts=792.0,
                crop_width_pts=612.0,
                crop_height_pts=792.0,
                intrinsic_rotation=0,
            )
        return PdfPageInfoDto(status="not_pdf")

    def get_text_runs(self, file_path, page_index):
        self._record("text", file_path, page_index)
        if file_path.endswith("A103.pdf"):
            return []
        if file_path.endswith("A101-overlay.pdf"):
            return [
                PdfTextRunDto(
                    text="Overlay note",
                    left=1.0,
                    top=2.0,
                    right=20.0,
                    bottom=8.0,
                )
            ]
        return [
            PdfTextRunDto(
                text="Private title block with a deliberately long embedded PDF text run",
                left=10.0,
                top=20.0,
                right=100.0,
                bottom=30.0,
            ),
            PdfTextRunDto(
                text="Door schedule",
                left=12.0,
                top=40.0,
                right=80.0,
                bottom=50.0,
            ),
        ]

    def get_vector_segments(self, file_path, page_index):
        self._record("vectors", file_path, page_index)
        if file_path.endswith("A103.pdf"):
            return []
        if file_path.endswith("A101-overlay.pdf"):
            return [PdfVectorSegmentDto(0.0, 0.0, 0.0, 20.0)]
        return [
            PdfVectorSegmentDto(0.0, 0.0, 10.0, 0.0),
            PdfVectorSegmentDto(10.0, 0.0, 10.0, 10.0),
            PdfVectorSegmentDto(0.0, 0.0, 10.0, 10.0),
        ]


class McpReadServiceTests(unittest.TestCase):
    def setUp(self):
        self.repo = FakeProjectRepository()
        self.pdf = FakePdfMetadataProvider()
        self.service = McpReadService(
            self.repo,
            [
                McpDatabaseRef(
                    database_id="db-1",
                    file_path=self.repo.file_path,
                    display_name="Demo",
                )
            ],
            pdf_metadata_provider=self.pdf,
        )

    def test_lists_projects_and_bids(self):
        projects = self.service.list_projects("db-1")
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0].uid, "project-1")
        bids = self.service.list_bids("db-1")
        self.assertEqual(len(bids), 1)
        self.assertEqual(bids[0].uid, "bid-1")

    def test_database_project_bid_and_hierarchy_lists_are_bounded(self):
        entry = self.repo.hierarchy.loaded_files[0]
        entry.bid_projects["project-2"] = HierarchyProjectInfo(
            name="Project Two",
            bids=[HierarchyBidInfo(uid="bid-2", name="Bid Two")],
        )
        entry.orphan_bids.append(HierarchyBidInfo(uid="bid-orphan", name="Orphan"))
        first_database = self.service.get_database("db-1")
        self.service.set_databases(
            [
                first_database,
                McpDatabaseRef(
                    database_id="db-2",
                    file_path=r"C:\jobs\private\second.mdb",
                    display_name="Second",
                ),
            ]
        )
        databases = self.service.list_databases(limit=1)
        projects = self.service.list_projects("db-1", limit=1)
        bids = self.service.list_bids("db-1", limit=1)
        hierarchy = self.service.get_hierarchy("db-1", limit=2)
        self.assertEqual(len(databases), 1)
        self.assertTrue(databases.meta.truncated)
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects.meta.total_count, 2)
        self.assertTrue(projects.meta.truncated)
        self.assertEqual(len(bids), 1)
        self.assertEqual(bids.meta.total_count, 3)
        self.assertTrue(bids.meta.truncated)
        self.assertEqual(hierarchy.status, "truncated")
        self.assertEqual(hierarchy.meta.returned_count, 2)
        self.assertEqual(hierarchy.meta.total_count, 3)
        self.assertEqual(len(hierarchy.projects), 2)
        self.assertEqual(hierarchy.orphan_bids, [])

    def test_compare_bids_delegates_loaded_bid_data_by_ref_no(self):
        project = self.repo.hierarchy.loaded_files[0].bid_projects["project-1"]
        project.bids.append(
            HierarchyBidInfo(
                uid="bid-2",
                name="Bid Two",
                page_count=2,
                condition_count=3,
            )
        )
        self.repo.bid_data_by_uid["bid-2"] = self.repo.bid_data
        result = self.service.compare_bids_by_ref_no("db-1", "bid-1", "bid-2", limit=0)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data.counts.unchanged, 3)
        self.assertEqual(result.data.counts.changed, 0)
        self.assertEqual(result.data.groups, [])
        self.assertTrue(result.data.bid_metadata_changed)
        self.assertFalse(result.meta.details_included)
        self.assertEqual(result.meta.limit, 1)

    def test_database_and_page_outputs_redact_local_paths(self):
        databases = self.service.list_databases()
        self.assertEqual(databases[0].basename, "demo.mdb")
        self.assertFalse("file_path" in asdict(databases[0]))
        pages = self.service.list_pages("db-1", "bid-1")
        self.assertEqual(pages[0].image_basename, "A101.pdf")
        self.assertEqual(pages[0].overlay_basename, "A101-overlay.pdf")
        self.assertEqual(pages[0].image_path_status, "configured")
        self.assertEqual(pages[0].overlay_path_status, "configured")
        self.assertFalse("image_path" in asdict(pages[0]))
        self.assertFalse("overlay_image_path" in asdict(pages[0]))

    def test_bid_comparison_preserves_old_new_direction_and_detail_request(self):
        project = self.repo.hierarchy.loaded_files[0].bid_projects["project-1"]
        project.bids.append(HierarchyBidInfo(uid="bid-2", name="New Bid"))
        new_data = deepcopy(self.repo.bid_data)
        new_data.bid_conditions["cond-1"].name = "New Count"
        extra = replace(new_data.bid_takeoffs[0], uid="new-takeoff")
        new_data.bid_takeoffs.append(extra)
        new_data.pages["page-1"].takeoffs.append(extra)
        self.repo.bid_data_by_uid["bid-2"] = new_data
        result = self.service.compare_bids_by_ref_no(
            "db-1", "bid-1", "bid-2", include_details=True, limit=1
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            (result.data.old_bid.uid, result.data.new_bid.uid), ("bid-1", "bid-2")
        )
        self.assertEqual(
            asdict(result.data.counts),
            {
                "unchanged": 2,
                "changed": 1,
                "added": 0,
                "removed": 0,
            },
        )
        self.assertEqual(len(result.data.groups), 1)
        self.assertEqual(
            asdict(result.data.groups[0].qty1),
            {
                "uom_label": "EA",
                "old": 2.0,
                "new": 3.0,
            },
        )
        self.assertEqual(result.data.groups[0].takeoffs, {"old": 2, "new": 3})
        self.assertEqual(len(result.data.details), 1)
        detail = result.data.details[0]
        self.assertEqual(
            (detail.ref_no, detail.old_condition_name, detail.new_condition_name),
            (1, "Visible Count", "New Count"),
        )
        self.assertTrue(detail.metadata_changed)
        self.assertTrue(detail.quantity_changed)
        self.assertTrue(result.meta.details_included)
        self.assertEqual((result.meta.limit, result.meta.detail_total_count), (1, 1))
        self.assertEqual(self.pdf.calls, [])

    def test_page_metadata_includes_safe_pdf_summary_without_paths(self):
        page = self.service.get_page_metadata("db-1", "bid-1", "page-1")
        self.assertEqual(page.source_kind, "composite")
        self.assertEqual(page.pdf_metadata_status, "ok")
        self.assertEqual(page.page_width, 612.0)
        self.assertEqual(page.page_height, 792.0)
        self.assertEqual(page.pdf_page_count, 3)
        self.assertTrue(page.has_embedded_text)
        self.assertEqual(page.text_run_count, 2)
        self.assertEqual(page.snap_line_count, 3)
        self.assertEqual(page.snap_point_count, 3)
        self.assertEqual(page.overlay_kind, "pdf")
        self.assertEqual(page.overlay_transform_summary.offset_x, 1.5)
        self.assertEqual(page.overlay_transform_summary.offset_y, 2.5)
        self.assertEqual(page.overlay_transform_summary.rotation, 0.75)
        self.assertFalse("image_path" in asdict(page))
        self.assertFalse("overlay_image_path" in asdict(page))

    def test_pdf_text_summary_is_bounded_and_redacted_by_default(self):
        summary = self.service.get_page_pdf_text_summary(
            "db-1", "bid-1", "page-1", limit=1
        )
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.source, "main")
        self.assertEqual(summary.meta.returned_count, 1)
        self.assertEqual(summary.meta.total_count, 2)
        self.assertTrue(summary.meta.has_more)
        self.assertEqual(summary.text_run_count, 2)
        self.assertGreater(summary.character_count, summary.returned_character_count)
        self.assertIsNone(summary.runs[0].text)
        self.assertTrue(summary.runs[0].snippet.startswith("Private title block"))

    def test_pdf_text_summary_selects_overlay_and_includes_requested_text(
        self,
    ):
        summary = self.service.get_page_pdf_text_summary(
            "db-1",
            "bid-1",
            "page-1",
            source="overlay",
            include_text=True,
            limit=5,
        )
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.source, "overlay")
        self.assertEqual(summary.meta.returned_count, 1)
        self.assertEqual(summary.runs[0].text, "Overlay note")
        self.assertEqual(summary.runs[0].left, 1.0)
        self.assertEqual(summary.runs[0].character_count, 12)

    def test_pdf_vectors_summary_is_bounded_and_reports_snap_counts(self):
        summary = self.service.get_page_pdf_vectors_summary(
            "db-1", "bid-1", "page-1", limit=2
        )
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.source, "main")
        self.assertEqual(summary.snap_line_count, 3)
        self.assertEqual(summary.snap_point_count, 3)
        self.assertEqual(summary.meta.returned_count, 2)
        self.assertTrue(summary.meta.has_more)
        self.assertEqual(summary.segments[0].orientation, "horizontal")
        self.assertEqual(summary.segments[1].orientation, "vertical")

    def test_pdf_summaries_handle_no_text_and_overlay_vectors(self):
        empty_text = self.service.get_page_pdf_text_summary("db-1", "bid-1", "page-3")
        self.assertEqual(empty_text.status, "empty")
        self.assertEqual(empty_text.meta.returned_count, 0)
        overlay_vectors = self.service.get_page_pdf_vectors_summary(
            "db-1", "bid-1", "page-1", source="overlay"
        )
        self.assertEqual(overlay_vectors.status, "ok")
        self.assertEqual(overlay_vectors.source, "overlay")
        self.assertEqual(overlay_vectors.snap_line_count, 1)
        self.assertEqual(overlay_vectors.segments[0].orientation, "vertical")

    def test_pdf_summary_rejects_unknown_source_without_path_inputs(self):
        with self.assertRaises(McpReadError):
            self.service.get_page_pdf_text_summary(
                "db-1", "bid-1", "page-1", source=r"C:\plans\A101.pdf"
            )

    def test_page_markups_summary_is_bounded_and_redacts_text(self):
        summary = self.service.get_page_markups_summary(
            "db-1", "bid-1", "page-1", limit=2
        )
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.total_markup_count, 3)
        self.assertEqual(summary.visible_markup_count, 3)
        self.assertEqual(summary.text_annotation_count, 1)
        self.assertEqual(summary.dimension_count, 1)
        self.assertEqual(summary.named_view_count, 1)
        self.assertEqual(summary.counts_by_type["text"], 1)
        self.assertEqual(summary.meta.limit, 2)
        self.assertEqual(summary.meta.returned_count, 2)
        self.assertEqual(summary.meta.total_count, 3)
        self.assertTrue(summary.meta.truncated)
        self.assertTrue(summary.meta.has_more)
        by_type = {sample.annotation_type: sample for sample in summary.samples}
        self.assertIn("text", by_type)
        self.assertIn("dimension", by_type)
        self.assertTrue(by_type["text"].text_snippet.startswith("Private owner note"))
        self.assertLess(
            len(by_type["text"].text_snippet),
            by_type["text"].text_character_count,
        )
        self.assertFalse("text" in asdict(by_type["text"]))
        self.assertFalse("position" in asdict(by_type["text"]))
        self.assertFalse("properties" in asdict(by_type["text"]))
        self.assertEqual(by_type["dimension"].length, 5.0)
        self.assertEqual(by_type["dimension"].linked_takeoff_count, 1)
        self.assertFalse("image_path" in asdict(summary))
        self.assertFalse("overlay_image_path" in asdict(summary))

    def test_page_overlay_summary_redacts_paths_and_reports_show_mode(self):
        summary = self.service.get_page_overlay_summary("db-1", "bid-1", "page-1")
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.source_kind, "composite")
        self.assertEqual(summary.image_basename, "A101.pdf")
        self.assertEqual(summary.overlay_basename, "A101-overlay.pdf")
        self.assertEqual(summary.overlay_kind, "pdf")
        self.assertTrue(summary.show_original)
        self.assertTrue(summary.show_overlay)
        self.assertEqual(summary.overlay_transform_summary.rotation, 0.75)
        self.assertFalse("image_path" in asdict(summary))
        self.assertFalse("overlay_image_path" in asdict(summary))

    def test_search_page_pdf_text_is_bounded_and_snippet_only(self):
        summary = self.service.search_page_pdf_text(
            "db-1", "bid-1", "page-1", query="schedule", limit=1
        )
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.source, "main")
        self.assertEqual(summary.match_count, 1)
        self.assertEqual(summary.meta.limit, 1)
        self.assertEqual(summary.meta.returned_count, 1)
        self.assertEqual(summary.meta.total_count, 1)
        self.assertFalse(summary.meta.truncated)
        self.assertFalse(summary.meta.has_more)
        self.assertEqual(summary.matches[0].snippet, "Door schedule")
        self.assertEqual(summary.matches[0].page_name, "A101")
        self.assertNotIn("text", asdict(summary.matches[0]))

    def test_search_page_pdf_text_rejects_unknown_source(self):
        with self.assertRaises(McpReadError):
            self.service.search_page_pdf_text(
                "db-1", "bid-1", "page-1", "schedule", source=r"C:\plans\A101.pdf"
            )

    def test_page_lists_include_sheet_sequence_and_limit_metadata(self):
        pages = self.service.list_pages("db-1", "bid-1", limit=2)
        self.assertEqual([page.uid for page in pages], ["page-1", "page-2"])
        self.assertEqual(pages[0].sheet_no, "S-101")
        self.assertEqual(pages[0].sequence, 10)
        self.assertEqual(pages.meta.limit, 2)
        self.assertEqual(pages.meta.returned_count, 2)
        self.assertEqual(pages.meta.total_count, 3)
        self.assertTrue(pages.meta.has_more)

    def test_hierarchy_lookup_does_not_fall_back_to_unmatched_file(self):
        self.repo.hierarchy.loaded_files[0].file_path = "other.mdb"
        with self.assertRaises(McpReadError):
            self.service.list_projects("db-1")

    def test_current_page_uses_saved_bid_selected_page(self):
        page = self.service.get_current_page("db-1", "bid-1")
        self.assertIsNotNone(page)
        self.assertEqual(page.uid, "page-2")
        self.assertTrue(page.is_pdf)

    def test_list_takeoffs_filters_visible_and_limit(self):
        takeoffs = self.service.list_takeoffs("db-1", "bid-1", limit=1)
        self.assertEqual([t.uid for t in takeoffs], ["takeoff-1"])
        self.assertEqual(takeoffs.meta.total_count, 3)
        self.assertTrue(takeoffs.meta.has_more)
        self.assertEqual(takeoffs[0].area_name, "Level One Deck")
        all_takeoffs = self.service.list_takeoffs("db-1", "bid-1")
        self.assertEqual(len(all_takeoffs), 3)
        self.assertIsNone(all_takeoffs[2].area_name)
        visible = self.service.list_takeoffs("db-1", "bid-1", visible_only=True)
        self.assertEqual(visible.meta.total_count, 2)
        geometry_takeoffs = self.service.list_takeoffs(
            "db-1", "bid-1", include_geometry=True, limit=99999
        )
        self.assertEqual(geometry_takeoffs.meta.limit, 250)
        self.assertIsNotNone(geometry_takeoffs[0].position)

    def test_area_tools_report_metadata_and_usage(self):
        areas = self.service.list_areas("db-1", "bid-1")
        self.assertEqual([area.uid for area in areas], ["area-1", "area-2"])
        self.assertEqual(areas[0].name, "Level One Deck")
        self.assertEqual(areas[0].guid, "{AREA-1}")
        self.assertEqual(areas[0].child_uids, ["area-2"])
        self.assertEqual(areas[0].takeoff_count, 2)
        self.assertEqual(areas[0].visible_takeoff_count, 2)
        self.assertEqual(areas[0].page_count, 1)
        summary = self.service.get_area_summary("db-1", "bid-1", "area-1")
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.area.name, "Level One Deck")
        self.assertEqual([page.page_uid for page in summary.pages], ["page-1"])
        self.assertEqual([child.uid for child in summary.children], ["area-2"])

    def test_unassigned_area_summary_uses_clear_synthetic_metadata(self):
        summary = self.service.get_area_summary("db-1", "bid-1", "0")
        self.assertEqual(summary.area.uid, "0")
        self.assertEqual(summary.area.name, "Unassigned")
        self.assertEqual(summary.area.takeoff_count, 1)
        self.assertEqual([page.page_uid for page in summary.pages], ["page-2"])

    def test_quantity_summary_reuses_domain_quantity_logic(self):
        quantities = self.service.get_page_quantity_summary("db-1", "bid-1", "page-1")
        self.assertEqual(len(quantities), 1)
        self.assertEqual(quantities[0].condition_uid, "cond-1")
        self.assertEqual(quantities[0].quantity1, 2.0)
        self.assertEqual(quantities[0].uom1_label, "EA")

    def test_search_takeoffs_uses_narrow_text_fields(self):
        matches = self.service.search_takeoffs("db-1", "bid-1", "visible")
        self.assertEqual([m.uid for m in matches], ["takeoff-1", "takeoff-2"])
        by_area_name = self.service.search_takeoffs("db-1", "bid-1", "deck")
        self.assertEqual([m.uid for m in by_area_name], ["takeoff-1", "takeoff-2"])
        filtered = self.service.search_takeoffs(
            "db-1", "bid-1", "visible", condition_uid="cond-1", limit=1
        )
        self.assertEqual([m.uid for m in filtered], ["takeoff-1"])

    def test_search_conditions_is_bounded(self):
        matches = self.service.search_conditions("db-1", "bid-1", "count", limit=1)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].uid, "cond-1")
        self.assertEqual(matches.meta.total_count, 2)
        self.assertTrue(matches.meta.truncated)

    def test_layers_that_could_not_be_read_are_not_listed_as_empty(self):
        bid = self.repo.bid_data_by_uid["bid-1"]
        bid.bid_layers = []
        self.assertEqual(self.service.list_layers("db-1", "bid-1"), [])
        bid.bid_layers_unread = True
        with self.assertRaisesRegex(McpReadError, "^The layers could not be read"):
            self.service.list_layers("db-1", "bid-1")

    def test_search_pages_layers_named_views_and_hotlinks(self):
        pages = self.service.search_pages("db-1", "bid-1", "S-102")
        self.assertEqual([page.uid for page in pages], ["page-2"])
        layers = self.service.list_layers("db-1", "bid-1")
        self.assertEqual([layer.name for layer in layers], ["Takeoff", "Hidden"])
        self.assertEqual(layers[0].condition_count, 2)
        self.assertEqual(layers[0].takeoff_count, 2)
        self.assertEqual(layers[0].annotation_count, 2)
        self.assertFalse(layers[1].visible)
        self.assertTrue(layers[1].is_locked)
        named_views = self.service.list_named_views("db-1", "bid-1")
        self.assertEqual(named_views[0].name, "Lobby Detail")
        self.assertEqual(named_views[0].page_name, "A101")
        self.assertEqual(named_views[0].width, 10.0)
        hotlinks = self.service.list_hotlinks("db-1", "bid-1", page_uid="page-2")
        self.assertEqual(hotlinks[0].target_named_view_uid, "view-1")
        self.assertEqual(hotlinks[0].target_page_uid, "page-1")
        self.assertEqual(hotlinks[0].target_page_name, "A101")

    def test_condition_summary_includes_pages_and_quantities(self):
        summary = self.service.get_condition_summary("db-1", "bid-1", "cond-1")
        self.assertEqual(summary.condition.uid, "cond-1")
        self.assertEqual(summary.takeoff_count, 2)
        self.assertEqual(summary.visible_takeoff_count, 2)
        self.assertEqual(summary.pages[0].page_uid, "page-1")
        self.assertEqual(summary.quantities[0].quantity1, 2.0)
        hidden = self.service.get_condition_summary("db-1", "bid-1", "cond-2")
        self.assertEqual((hidden.takeoff_count, hidden.visible_takeoff_count), (1, 0))

    def test_selected_takeoffs_summary_uses_selected_ids(self):
        summary = self.service.get_selected_takeoffs_summary(
            "db-1", "bid-1", ["takeoff-2", "missing"]
        )
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.selected_takeoff_count, 1)
        self.assertEqual(summary.missing_takeoff_uids, ["missing"])
        self.assertEqual(summary.takeoffs[0].uid, "takeoff-2")
        self.assertEqual(summary.takeoffs[0].area_name, "Level One Deck")
        self.assertEqual(summary.pages[0].page_uid, "page-1")

    def test_selected_takeoffs_summary_handles_no_selection(self):
        summary = self.service.get_selected_takeoffs_summary("db-1", "bid-1", [])
        self.assertEqual(summary.status, "no_selection")

    def test_selected_takeoffs_summary_deduplicates_and_bounds_all_ids(self):
        summary = self.service.get_selected_takeoffs_summary(
            "db-1",
            "bid-1",
            ["takeoff-1", "takeoff-1", "missing-1", "missing-2"],
            limit=2,
        )
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.selected_takeoff_count, 1)
        self.assertEqual([takeoff.uid for takeoff in summary.takeoffs], ["takeoff-1"])
        self.assertEqual(summary.missing_takeoff_uids, ["missing-1"])
        self.assertEqual(summary.quantities[0].quantity1, 1.0)
        self.assertEqual(summary.meta.returned_count, 2)
        self.assertEqual(summary.meta.total_count, 3)
        self.assertTrue(summary.meta.has_more)

    def test_selected_pages_summary_preserves_multi_page_selection_order(self):
        summary = self.service.get_selected_pages_summary(
            "db-1",
            "bid-1",
            ["page-2", "page-1", "missing"],
            active_view="3d",
            active_page_uid="page-1",
        )
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.active_view, "3d")
        self.assertEqual(summary.active_page_uid, "page-1")
        self.assertEqual(summary.selected_page_uids, ["page-2", "page-1"])
        self.assertEqual(summary.missing_page_uids, ["missing"])
        self.assertEqual([page.uid for page in summary.pages], ["page-2", "page-1"])

    def test_selected_pages_summary_deduplicates_and_bounds_all_ids(self):
        summary = self.service.get_selected_pages_summary(
            "db-1",
            "bid-1",
            ["page-2", "page-2", "missing-1", "page-1"],
            limit=2,
        )
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.selected_page_uids, ["page-2"])
        self.assertEqual(summary.missing_page_uids, ["missing-1"])
        self.assertEqual([page.uid for page in summary.pages], ["page-2"])
        self.assertEqual(summary.meta.returned_count, 2)
        self.assertEqual(summary.meta.total_count, 3)
        self.assertTrue(summary.meta.has_more)

    def test_consistency_checks_find_unused_pages_and_conditions(self):
        pages = self.service.find_pages_without_takeoffs("db-1", "bid-1")
        self.assertEqual([page.uid for page in pages], ["page-3"])
        conditions = self.service.find_conditions_without_takeoffs("db-1", "bid-1")
        self.assertEqual([condition.uid for condition in conditions], ["cond-3"])

    def test_bid_quantity_summary_has_stable_shape_and_limit_metadata(self):
        summary = self.service.get_bid_quantity_summary("db-1", "bid-1", limit=1)
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.meta.limit, 1)
        self.assertEqual(summary.meta.returned_count, 1)
        self.assertEqual(summary.meta.total_count, 2)
        first = summary.conditions[0]
        self.assertEqual(first.condition.uid, "cond-1")
        self.assertEqual(first.page_count, 1)
        self.assertFalse(first.zero_quantity)

    def test_structured_summary_uses_default_type_area_grouping(self):
        summary = self.service.get_summary("db-1", "bid-1")
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.bid_name, "Bid One")
        self.assertEqual(summary.project_uid, "project-1")
        self.assertEqual(summary.project_name, "Project One")
        self.assertFalse(summary.grouping.group_by_page)
        self.assertTrue(summary.grouping.group_by_type)
        self.assertTrue(summary.grouping.group_by_area)
        self.assertEqual(
            summary.root_label,
            CONDITION_SUMMARY_SERVICE_LABEL_CONDITIONS_PROJECT.format(
                project_name="Bid One"
            ),
        )
        self.assertEqual(
            [node.label for node in summary.nodes],
            ["Foundation", "Type B"],
        )
        folder = summary.nodes[0]
        self.assertEqual(folder.kind, SUMMARY_NODE_FOLDER)
        self.assertEqual(folder.folder_path, ["Foundation"])
        self.assertEqual(folder.children[0].kind, SUMMARY_NODE_GROUP)
        self.assertEqual(folder.children[0].group_level, SUMMARY_GROUP_TYPE)
        self.assertEqual(folder.children[0].children[0].group_level, SUMMARY_GROUP_AREA)
        condition = folder.children[0].children[0].children[0]
        self.assertEqual(condition.kind, SUMMARY_NODE_CONDITION)
        self.assertEqual(condition.condition_uid, "cond-1")
        self.assertEqual(condition.type_name, "Type A")
        self.assertEqual(condition.area, "Level One Deck")
        self.assertEqual(condition.values.name, "Visible Count")
        self.assertEqual(condition.values.height, "1' 0\"")
        self.assertEqual(condition.values.height_inches, 12.0)
        self.assertEqual(condition.values.quantity1, 2.0)
        self.assertEqual(condition.values.uom1_label, "EA")
        self.assertEqual(condition.values.notes, "Visible notes")
        self.assertTrue(condition.copyable)
        self.assertTrue(condition.deletable)

    def test_structured_summary_supports_all_grouping_combinations(self):
        cases = [
            ((False, False, False), set()),
            ((False, False, True), {SUMMARY_GROUP_AREA}),
            ((False, True, False), {SUMMARY_GROUP_TYPE}),
            ((True, False, False), {SUMMARY_GROUP_PAGE}),
            ((False, True, True), {SUMMARY_GROUP_TYPE, SUMMARY_GROUP_AREA}),
            ((True, False, True), {SUMMARY_GROUP_PAGE, SUMMARY_GROUP_AREA}),
            ((True, True, False), {SUMMARY_GROUP_PAGE, SUMMARY_GROUP_TYPE}),
            (
                (True, True, True),
                {SUMMARY_GROUP_PAGE, SUMMARY_GROUP_TYPE, SUMMARY_GROUP_AREA},
            ),
        ]
        for flags, expected_levels in cases:
            with self.subTest(flags=flags):
                summary = self.service.get_summary(
                    "db-1",
                    "bid-1",
                    group_by_page=flags[0],
                    group_by_type=flags[1],
                    group_by_area=flags[2],
                )
                self.assertEqual(summary.status, "ok")
                self.assertEqual(
                    (
                        summary.grouping.group_by_page,
                        summary.grouping.group_by_type,
                        summary.grouping.group_by_area,
                    ),
                    flags,
                )
                group_levels = {
                    node.group_level
                    for node in self._summary_nodes(summary.nodes)
                    if node.kind == SUMMARY_NODE_GROUP
                }
                self.assertEqual(group_levels, expected_levels)

    def test_structured_summary_excludes_unused_conditions(self):
        summary = self.service.get_summary("db-1", "bid-1", group_by_type=False)
        condition_uids = [
            node.condition_uid
            for node in self._summary_nodes(summary.nodes)
            if node.condition_uid
        ]
        self.assertIn("cond-1", condition_uids)
        self.assertIn("cond-2", condition_uids)
        self.assertNotIn("cond-3", condition_uids)

    def test_structured_summary_preserves_multi_area_total_and_details(self):
        self.repo.bid_data.bid_takeoffs.append(
            Takeoff(
                uid="takeoff-3",
                condition_uid="cond-1",
                page_uid="page-1",
                area_uid="area-2",
            )
        )
        summary = self.service.get_summary(
            "db-1",
            "bid-1",
            group_by_page=False,
            group_by_type=False,
            group_by_area=False,
        )
        nodes = self._summary_nodes(summary.nodes)
        total = next(
            node for node in nodes if node.kind == SUMMARY_NODE_MULTI_AREA_TOTAL
        )
        self.assertEqual(total.condition_uid, "cond-1")
        self.assertEqual(total.area, SUMMARY_MULTI_AREA_TOTAL_LABEL)
        self.assertEqual(total.values.quantity1, 3.0)
        self.assertEqual(
            [child.kind for child in total.children],
            [SUMMARY_NODE_AREA_DETAIL, SUMMARY_NODE_AREA_DETAIL],
        )
        self.assertEqual(
            [child.area for child in total.children],
            ["Level One Deck", "Nested Area"],
        )

    def test_the_summary_says_that_the_condition_folders_could_not_be_read(self):
        bid = self.repo.bid_data
        folders = dict(bid.bid_condition_folders)
        self.assertEqual(self.service.get_summary("db-1", "bid-1").message, "")
        bid.bid_condition_folders = {}
        self.assertEqual(self.service.get_summary("db-1", "bid-1").message, "")
        bid.condition_folders_unread = True
        summary = self.service.get_summary("db-1", "bid-1")
        self.assertEqual(summary.status, "ok")
        self.assertEqual(
            summary.message,
            "The condition folders could not be read. The conditions are shown "
            "without their folders.",
        )
        nodes = self._summary_nodes(summary.nodes)
        self.assertIn("cond-1", [node.condition_uid for node in nodes])
        self.assertNotIn(SUMMARY_NODE_FOLDER, [node.kind for node in nodes])
        bid.bid_condition_folders = folders
        bid.condition_folders_unread = False
        summary = self.service.get_summary("db-1", "bid-1")
        self.assertEqual((summary.message, summary.nodes[0].label), ("", "Foundation"))

    def test_the_summary_of_a_bid_outside_every_project_has_an_empty_project_name(self):
        entry = self.repo.hierarchy.loaded_files[0]
        entry.orphan_bids.append(entry.bid_projects.pop("project-1").bids[0])
        summary = self.service.get_summary("db-1", "bid-1")
        self.assertEqual((summary.project_uid, summary.project_name), (None, ""))

    def test_the_summary_says_nothing_about_layers_that_could_not_be_read(self):
        self.repo.bid_data.bid_layers_unread = True
        summary = self.service.get_summary("db-1", "bid-1")
        self.assertEqual((summary.status, summary.message), ("ok", ""))

    def test_structured_summary_reports_empty_and_truncated_results(self):
        self.repo.bid_data.bid_takeoffs.clear()
        empty = self.service.get_summary("db-1", "bid-1")
        self.assertEqual(empty.status, "empty")
        self.assertEqual(empty.total_node_count, 0)
        self.assertEqual(empty.meta.returned_count, 0)
        self.assertEqual(empty.nodes, [])
        self.repo = FakeProjectRepository()
        self.service = McpReadService(
            self.repo,
            [
                McpDatabaseRef(
                    database_id="db-1",
                    file_path=self.repo.file_path,
                    display_name="Demo",
                )
            ],
            pdf_metadata_provider=FakePdfMetadataProvider(),
        )
        limited = self.service.get_summary("db-1", "bid-1", limit=2)
        self.assertEqual(limited.status, "truncated")
        self.assertEqual(limited.meta.limit, 2)
        self.assertEqual(limited.meta.returned_count, 2)
        self.assertEqual(len(self._summary_nodes(limited.nodes)), 2)
        self.assertGreater(limited.meta.total_count, 2)
        self.assertTrue(limited.meta.has_more)

    def test_summary_limits_are_clamped_and_report_exact_counts(self):
        summary = self.service.get_bid_quantity_summary("db-1", "bid-1", limit=0)
        self.assertEqual(summary.status, "truncated")
        self.assertEqual(summary.meta.limit, 1)
        self.assertEqual(summary.meta.returned_count, 1)
        self.assertEqual(summary.meta.total_count, 2)
        self.assertTrue(summary.meta.truncated)
        empty = self.service.find_duplicate_conditions("db-1", "bid-1", limit=99999)
        self.assertEqual(empty.status, "empty")
        self.assertEqual(empty.meta.limit, 5000)
        self.assertEqual(empty.meta.returned_count, 0)
        self.assertEqual(empty.meta.total_count, 0)
        self.assertFalse(empty.meta.truncated)

    def test_scope_duplicate_zero_unplaced_and_page_context_checks(self):
        duplicate = Condition(uid="cond-4", name="Visible Count", ref_no=4)
        self.repo.bid_data.bid_conditions[duplicate.uid] = duplicate
        unplaced = Takeoff(uid="unplaced-1", condition_uid="cond-1", page_uid="")
        self.repo.bid_data.bid_takeoffs.append(unplaced)
        zero_line = Condition(
            uid="cond-5",
            name="Zero line",
            ref_no=5,
            condition_type=Condition.TYPE_LINEAR,
            calc_type1=CALC_LINEAR_LENGTH,
            uom1=UOM_LINEAR_FEET,
        )
        self.repo.bid_data.bid_conditions[zero_line.uid] = zero_line
        self.repo.bid_data.bid_takeoffs.append(
            Takeoff(
                uid="zero-1",
                condition_uid="cond-5",
                page_uid="page-1",
                position=[4, 4, 4, 4],
            )
        )
        gaps = self.service.review_scope_gaps("db-1", "bid-1")
        self.assertEqual(gaps.status, "ok")
        self.assertEqual(gaps.meta.total_count, 4)
        self.assertEqual(gaps.meta.returned_count, 4)
        self.assertEqual([page.uid for page in gaps.pages_without_takeoffs], ["page-3"])
        self.assertEqual([t.uid for t in gaps.takeoffs_missing_pages], ["unplaced-1"])
        duplicates = self.service.find_duplicate_conditions("db-1", "bid-1")
        self.assertEqual(duplicates.status, "ok")
        self.assertEqual(duplicates.groups[0].name, "Visible Count")
        self.assertEqual(
            [condition.uid for condition in duplicates.groups[0].conditions],
            ["cond-1", "cond-4"],
        )
        zero = self.service.find_zero_quantity_conditions("db-1", "bid-1")
        self.assertEqual([item.condition.uid for item in zero.conditions], ["cond-5"])
        unplaced_summary = self.service.find_unplaced_takeoffs("db-1", "bid-1")
        self.assertEqual(
            [takeoff.uid for takeoff in unplaced_summary.takeoffs],
            ["unplaced-1"],
        )
        page_context = self.service.get_page_context("db-1", "bid-1", "page-1")
        self.assertEqual(page_context.status, "ok")
        self.assertEqual(page_context.page_label, "A101")
        self.assertEqual(page_context.source_file_name, "A101.pdf")
        self.assertTrue(page_context.has_pdf_source)
        self.assertEqual(page_context.page_text_status, "deferred")

    def test_rejects_unknown_database_and_filter_ids(self):
        with self.assertRaises(McpReadError):
            self.service.list_projects("missing")
        with self.assertRaises(McpReadError):
            self.service.list_takeoffs("db-1", "bid-1", page_uid="missing")
        with self.assertRaises(McpReadError):
            self.service.list_takeoffs("db-1", "bid-1", condition_uid="missing")

    def test_failed_database_read_stops_before_bid_read_and_preserves_error(self):
        self.repo.load_file = Mock(
            return_value=FileLoadResult(
                success=False, error_message="Database could not be read"
            )
        )
        self.repo.load_bid = Mock(wraps=self.repo.load_bid)
        with self.assertRaisesRegex(McpReadError, "Database could not be read"):
            self.service.list_pages("db-1", "bid-1")
        self.repo.load_file.assert_called_once_with(self.repo.file_path)
        self.repo.load_bid.assert_not_called()
        self.assertEqual(self.pdf.calls, [])

    def test_unknown_database_never_reaches_repository_and_registry_replacement_takes_effect(
        self,
    ):
        self.service.set_databases([])
        with self.assertRaisesRegex(McpReadError, "Unknown database_id"):
            self.service.list_pages("db-1", "bid-1")
        self.assertEqual(self.repo.calls, [])
        self.assertEqual(self.service.list_databases(), [])
        self.service.set_databases(
            [McpDatabaseRef("db-1", self.repo.file_path, "New name")]
        )
        self.assertEqual(self.service.list_databases()[0].display_name, "New name")
        self.assertEqual(len(self.service.list_pages("db-1", "bid-1")), 3)
        self.assertEqual(
            self.repo.calls,
            [
                ("load_file", self.repo.file_path),
                ("load_bid", "bid-1", self.repo.file_path),
            ],
        )

    def test_existing_empty_bid_is_distinct_from_unknown_bid(self):
        self.repo.bid_data_by_uid["bid-1"] = BidLoadResult()
        pages = self.service.list_pages("db-1", "bid-1")
        self.assertEqual(pages, [])
        self.assertEqual(pages.status, "empty")
        self.assertIsNone(self.service.get_current_page("db-1", "bid-1"))
        with self.assertRaisesRegex(McpReadError, "Unknown bid_uid: missing"):
            self.service.list_pages("db-1", "missing")
        with self.assertRaisesRegex(McpReadError, "Unknown project_uid: missing"):
            self.service.list_bids("db-1", project_uid="missing")

    def test_current_page_falls_back_to_first_ordered_page_without_pdf_reads(self):
        self.repo.bid_data.selected_page_uid = "deleted-page"
        self.repo.bid_data.pages = dict(
            reversed(list(self.repo.bid_data.pages.items()))
        )
        page = self.service.get_current_page("db-1", "bid-1")
        self.assertEqual(page.uid, "page-1")
        self.assertEqual(self.pdf.calls, [])
        self.assertEqual(self.repo.bid_data.selected_page_uid, "deleted-page")

    def test_condition_page_and_layer_lists_sort_before_truncation(self):
        data = self.repo.bid_data
        data.pages = dict(reversed(list(data.pages.items())))
        data.bid_conditions = dict(reversed(list(data.bid_conditions.items())))
        data.bid_layers.reverse()
        self.assertEqual(
            [v.uid for v in self.service.list_pages("db-1", "bid-1", limit=1)],
            ["page-1"],
        )
        self.assertEqual(
            [v.uid for v in self.service.list_conditions("db-1", "bid-1", limit=1)],
            ["cond-1"],
        )
        self.assertEqual(
            [v.uid for v in self.service.list_layers("db-1", "bid-1", limit=1)],
            ["layer-1"],
        )
        self.assertEqual(self.pdf.calls, [])

    def test_takeoff_geometry_dtos_do_not_alias_or_mutate_repository_objects(self):
        before = deepcopy(self.repo.bid_data)
        rows = self.service.list_takeoffs("db-1", "bid-1", include_geometry=True)
        self.assertEqual(rows[0].position, [1.0, 2.0])
        self.assertEqual(self.repo.bid_data, before)
        rows[0].position.append(99)
        rows[0].condition_name = "Changed result"
        self.assertEqual(self.repo.bid_data, before)
        again = self.service.list_takeoffs("db-1", "bid-1", include_geometry=True)
        self.assertEqual(again[0].position, [1.0, 2.0])
        redacted = self.service.list_takeoffs("db-1", "bid-1")
        self.assertTrue(all(row.position is None for row in redacted))

    def test_geometry_limit_caps_actual_output_not_only_metadata(self):
        original = self.repo.bid_data.bid_takeoffs[0]
        self.repo.bid_data.bid_takeoffs = [
            replace(original, uid=f"t-{i}") for i in range(260)
        ]
        rows = self.service.list_takeoffs(
            "db-1", "bid-1", include_geometry=True, limit=99999
        )
        self.assertEqual(len(rows), 250)
        self.assertEqual(
            (rows.meta.limit, rows.meta.returned_count, rows.meta.total_count),
            (250, 250, 260),
        )
        self.assertTrue(rows.meta.has_more)
        self.assertEqual((rows[0].uid, rows[-1].uid), ("t-0", "t-249"))
        all_rows = self.service.list_takeoffs("db-1", "bid-1", limit=99999)
        self.assertEqual(len(all_rows), 260)
        self.assertFalse(all_rows.meta.truncated)
        self.assertTrue(all(row.position is None for row in all_rows))

    def test_pdf_limits_bound_run_count_and_embedded_text_length(self):
        text = "a" * 650
        runs = [
            PdfTextRunDto(text=text, left=i, top=2, right=i + 1, bottom=3)
            for i in range(55)
        ]
        self.pdf.get_text_runs = Mock(return_value=runs)
        summary = self.service.get_page_pdf_text_summary(
            "db-1", "bid-1", "page-2", include_text=True, limit=99999
        )
        self.pdf.get_text_runs.assert_called_once_with(r"C:\plans\A102.pdf", 1)
        self.assertEqual(
            (summary.meta.limit, len(summary.runs), summary.text_run_count),
            (50, 50, 55),
        )
        self.assertEqual(summary.character_count, 650 * 55)
        self.assertEqual(summary.returned_character_count, 650 * 50)
        self.assertTrue(summary.meta.has_more)
        self.assertTrue(all(run.text == "a" * 500 for run in summary.runs))
        self.assertTrue(all(run.snippet == "a" * 77 + "..." for run in summary.runs))
        self.assertEqual([run.text for run in runs], [text] * 55)

    def test_pdf_vector_cap_keeps_total_counts_for_entire_source(self):
        segments = [PdfVectorSegmentDto(i, 0, i + 1, 0) for i in range(105)]
        self.pdf.get_vector_segments = Mock(return_value=segments)
        summary = self.service.get_page_pdf_vectors_summary(
            "db-1", "bid-1", "page-2", limit=99999
        )
        self.pdf.get_vector_segments.assert_called_once_with(r"C:\plans\A102.pdf", 1)
        self.assertEqual((len(summary.segments), summary.meta.limit), (100, 100))
        self.assertEqual(
            (summary.snap_line_count, summary.snap_point_count), (105, 106)
        )
        self.assertTrue(summary.meta.truncated)
        self.assertTrue(all(segment.length == 1 for segment in summary.segments))

    def test_pdf_auto_source_falls_back_to_overlay_but_explicit_main_does_not(self):
        page = self.repo.bid_data.pages["page-1"]
        page.image_path = "scan.tif"
        page.page_index = 7
        summary = self.service.get_page_pdf_text_summary("db-1", "bid-1", "page-1")
        self.assertEqual((summary.status, summary.source), ("ok", "overlay"))
        self.assertEqual(
            self.pdf.calls,
            [
                ("info", r"C:\plans\A101-overlay.pdf", 0),
                ("text", r"C:\plans\A101-overlay.pdf", 0),
            ],
        )
        self.pdf.calls.clear()
        explicit = self.service.get_page_pdf_text_summary(
            "db-1", "bid-1", "page-1", source="main"
        )
        self.assertEqual(explicit.status, "not_pdf")
        self.assertEqual(explicit.runs, [])
        self.assertEqual(self.pdf.calls, [])

    def test_a_page_the_pdf_does_not_have_reports_page_not_found_and_no_content(self):
        self.pdf.get_page_info = lambda _path, _index: PdfPageInfoDto(
            status="page_not_found", page_count=3
        )
        ids = ("db-1", "bid-1", "page-2")
        text = self.service.get_page_pdf_text_summary(*ids)
        vectors = self.service.get_page_pdf_vectors_summary(*ids)
        search = self.service.search_page_pdf_text(*ids, query="door")
        for summary in (text, vectors, search):
            with self.subTest(type(summary).__name__):
                self.assertEqual(
                    (summary.status, summary.source_status), ("page_not_found",) * 2
                )
        self.assertEqual((text.runs, text.text_run_count), ([], 0))
        self.assertEqual((vectors.segments, vectors.snap_line_count), ([], 0))
        self.assertEqual((search.matches, search.match_count), ([], 0))
        self.assertEqual(self.pdf.calls, [])
        self.pdf.get_text_runs = self.pdf.get_vector_segments = lambda *_args: []
        page = self.service.get_page_metadata(*ids)
        self.assertEqual(
            (page.pdf_metadata_status, page.pdf_page_count, page.has_embedded_text),
            ("page_not_found", 3, False),
        )

    def pdf_summaries(self, page_uid="page-1", **options):
        ids = ("db-1", "bid-1", page_uid)
        return (
            self.service.get_page_pdf_text_summary(*ids, **options),
            self.service.get_page_pdf_vectors_summary(*ids, **options),
            self.service.search_page_pdf_text(*ids, "door", **options),
        )

    def test_a_missing_or_unreadable_pdf_is_named_and_not_empty(self):
        for status in ("missing", "unavailable"):
            self.pdf.get_page_info = lambda _path, _index, status=status: (
                PdfPageInfoDto(status=status)
            )
            for summary in self.pdf_summaries(source="main"):
                with self.subTest(type(summary).__name__, status=status):
                    self.assertEqual(
                        (summary.status, summary.source, summary.source_status),
                        (status, "main", status),
                    )
        self.assertEqual(self.pdf.calls, [])

    def test_pdf_reads_refuse_an_unknown_page(self):
        ids = ("db-1", "bid-1", "nope")
        for read in (
            lambda: self.service.get_page_pdf_text_summary(*ids),
            lambda: self.service.get_page_pdf_vectors_summary(*ids),
            lambda: self.service.search_page_pdf_text(*ids, "door"),
        ):
            with self.assertRaisesRegex(McpReadError, "^Unknown page_uid: nope$"):
                read()

    def test_pdf_reads_name_the_source_and_bound_the_limit(self):
        page = self.repo.bid_data.pages["page-1"]
        page.overlay_image_path = ""
        for image_path, status in (
            (page.image_path, "configured"),
            ("", "not_configured"),
            ("scan.tif", "not_pdf"),
        ):
            page.image_path = image_path
            for limit, limits in (
                ("abc", (10, 20, 10)),
                (10**6, (50, 100, 50)),
                (3, (3, 3, 3)),
            ):
                with self.subTest(status=status, limit=limit):
                    summaries = self.pdf_summaries(source="main", limit=limit)
                    self.assertEqual(
                        tuple(summary.meta.limit for summary in summaries), limits
                    )
                    self.assertEqual(
                        [(item.source, item.source_status) for item in summaries],
                        [("main", status)] * 3,
                    )

    def test_a_blank_search_names_the_source_and_reads_nothing(self):
        for query in ("", " ", None):
            with self.subTest(query=query):
                summary = self.service.search_page_pdf_text(
                    "db-1", "bid-1", "page-1", query, source="main", limit=7
                )
                self.assertEqual(
                    (
                        summary.status,
                        summary.query,
                        summary.source,
                        summary.source_status,
                        summary.meta.limit,
                    ),
                    ("empty", "", "main", "configured", 7),
                )
        self.assertEqual(self.pdf.calls, [])

    def test_search_matches_name_the_source_and_empty_text_counts_nothing(self):
        self.pdf.get_text_runs = lambda _path, _index: [
            PdfTextRunDto("", 0, 0, 1, 1),
            PdfTextRunDto("xx", 0, 0, 1, 1),
        ]
        ids = ("db-1", "bid-1", "page-1")
        search = self.service.search_page_pdf_text(*ids, "xx", source="main")
        self.assertEqual(
            [(match.source, match.snippet) for match in search.matches],
            [("main", "xx")],
        )
        text = self.service.get_page_pdf_text_summary(*ids, source="main")
        self.assertEqual((text.character_count, text.returned_character_count), (2, 2))

    def test_blank_and_raster_pages_report_status_without_calling_pdf_provider(self):
        page = self.repo.bid_data.pages["page-1"]
        page.overlay_image_path = None
        for image_path, expected in ((None, "not_configured"), ("scan.tif", "not_pdf")):
            with self.subTest(image_path=image_path):
                page.image_path = image_path
                text = self.service.get_page_pdf_text_summary("db-1", "bid-1", "page-1")
                vectors = self.service.get_page_pdf_vectors_summary(
                    "db-1", "bid-1", "page-1"
                )
                metadata = self.service.get_page_metadata("db-1", "bid-1", "page-1")
                self.assertEqual(
                    (text.status, vectors.status, metadata.pdf_metadata_status),
                    (expected,) * 3,
                )
                self.assertEqual(text.runs, [])
                self.assertEqual(vectors.segments, [])
        self.assertEqual(self.pdf.calls, [])

    def test_unavailable_pdf_metadata_preserves_model_dimensions_and_status(self):
        page = self.repo.bid_data.pages["page-1"]
        page.width_pts, page.height_pts = 480.0, 720.0
        without_provider = McpReadService(
            self.repo, [McpDatabaseRef("db-1", self.repo.file_path, "Demo")]
        )
        result = without_provider.get_page_metadata("db-1", "bid-1", "page-1")
        self.assertEqual(result.pdf_metadata_status, "unavailable")
        self.assertEqual((result.page_width, result.page_height), (480.0, 720.0))
        self.pdf.get_page_info = Mock(return_value=PdfPageInfoDto(status="error"))
        result = self.service.get_page_metadata("db-1", "bid-1", "page-1")
        self.assertEqual(result.pdf_metadata_status, "error")
        self.assertEqual((result.page_width, result.page_height), (480.0, 720.0))
        self.pdf.get_page_info.assert_called_once_with(r"C:\plans\A101.pdf", 0)

    def test_pdf_search_matches_case_insensitively_and_centers_bounded_snippet(self):
        text = "before " * 100 + "Door Schedule" + " after" * 100
        self.pdf.get_text_runs = Mock(
            return_value=[PdfTextRunDto(text=text, left=1, top=2, right=3, bottom=4)]
        )
        summary = self.service.search_page_pdf_text(
            "db-1", "bid-1", "page-2", "  DOOR   schedule  "
        )
        self.assertEqual(summary.query, "DOOR schedule")
        self.assertEqual(summary.match_count, 1)
        match = summary.matches[0]
        self.assertIn("Door Schedule", match.snippet)
        self.assertLessEqual(len(match.snippet), 126)
        self.assertTrue(match.snippet.startswith("..."))
        self.assertTrue(match.snippet.endswith("..."))
        self.assertEqual(
            (match.left, match.top, match.right, match.bottom), (1, 2, 3, 4)
        )
        self.assertEqual(match.character_count, len(text))
        self.assertNotIn("text", asdict(match))

    def test_blank_search_and_empty_selection_do_not_read_database_or_pdf(self):
        for search in (
            self.service.search_pages,
            self.service.search_conditions,
            self.service.search_takeoffs,
        ):
            self.assertEqual(search("db-1", "bid-1", "  "), [])
        selected_pages = self.service.get_selected_pages_summary("db-1", "bid-1", [])
        selected_takeoffs = self.service.get_selected_takeoffs_summary(
            "db-1", "bid-1", []
        )
        self.assertEqual(
            (selected_pages.status, selected_takeoffs.status), ("no_selection",) * 2
        )
        self.assertEqual(self.repo.calls, [])
        self.assertEqual(self.pdf.calls, [])
        text = self.service.search_page_pdf_text("db-1", "bid-1", "page-1", "  ")
        self.assertEqual(text.status, "empty")
        self.assertEqual(text.matches, [])
        self.assertEqual(self.pdf.calls, [])

    def test_missing_selected_ids_report_stale_selection_not_successful_empty_selection(
        self,
    ):
        pages = self.service.get_selected_pages_summary(
            "db-1", "bid-1", ["missing", "missing"]
        )
        takeoffs = self.service.get_selected_takeoffs_summary(
            "db-1", "bid-1", ["missing", "missing"]
        )
        self.assertEqual((pages.status, takeoffs.status), ("stale_selection",) * 2)
        self.assertEqual(pages.missing_page_uids, ["missing"])
        self.assertEqual(takeoffs.missing_takeoff_uids, ["missing"])
        self.assertEqual(pages.pages, [])
        self.assertEqual(takeoffs.takeoffs, [])
        self.assertEqual((pages.meta.total_count, takeoffs.meta.total_count), (1, 1))

    def test_scope_gap_limit_is_shared_across_categories(self):
        self.repo.bid_data.bid_takeoffs.append(
            Takeoff(uid="lost", condition_uid="missing", page_uid="missing")
        )
        summary = self.service.review_scope_gaps("db-1", "bid-1", limit=3)
        self.assertEqual(summary.meta.total_count, 4)
        self.assertEqual(summary.meta.returned_count, 3)
        self.assertTrue(summary.meta.truncated)
        self.assertEqual([p.uid for p in summary.pages_without_takeoffs], ["page-3"])
        self.assertEqual(
            [c.uid for c in summary.conditions_without_takeoffs], ["cond-3"]
        )
        self.assertEqual([t.uid for t in summary.takeoffs_missing_pages], ["lost"])
        self.assertEqual(summary.takeoffs_missing_conditions, [])

    def test_the_overlay_scale_is_the_part_of_the_page_width(self):
        page = self.repo.bid_data.pages["page-1"]
        page.width_pts, page.height_pts = 612.0, 792.0
        sheet = (8.5, 11.0)
        for rotation in (0, 90):
            for factors, feet_per_inch in (((0.125, 12.0), 8), ((1.0, 240.0), 20)):
                with self.subTest(rotation=rotation, factors=factors):
                    page.rotation = rotation
                    page.scale_factor1, page.scale_factor2 = factors
                    width, height = (side * feet_per_inch * 12 for side in sheet)
                    scales = []
                    for part, height_part in (
                        (1.0, 1.0),
                        (0.5, 0.5),
                        (0.5, 1.0),
                        (1.0, 0.25),
                        (0.0, 0.0),
                    ):
                        page.overlay_rect = (
                            0.0,
                            0.0,
                            width * part,
                            height * height_part,
                        )
                        summary = self.service.get_page_overlay_summary(
                            "db-1", "bid-1", "page-1"
                        )
                        transform = summary.overlay_transform_summary
                        self.assertEqual(transform.rect_width, width * part)
                        scales.append(transform.scale)
                    self.assertEqual(scales, [1.0, 0.5, 0.5, 1.0, 0.0])

    def test_summary_heights_follow_the_measure_base_of_the_bid(self):
        bid = self.repo.hierarchy.loaded_files[0].bid_projects["project-1"].bids[0]
        for measure_base, height in ((0, "1' 0\""), (1, "304.8")):
            bid.measure_base = measure_base
            nodes = self._summary_nodes(self.service.get_summary("db-1", "bid-1").nodes)
            values = next(n.values for n in nodes if n.condition_uid == "cond-1")
            with self.subTest(measure_base=measure_base):
                self.assertEqual((values.height, values.height_inches), (height, 12.0))

    def _summary_nodes(self, nodes):
        result = []
        for node in nodes:
            result.append(node)
            result.extend(self._summary_nodes(node.children))
        return result


class FakeDatabaseParser:
    """Two databases in memory; each parse returns a new copy of the current bids."""

    def __init__(self):
        self.bids = {"one.mdb": {"1": "Old name"}, "two.mdb": {"9": "Other"}}
        self.parses = []
        self.refreshed = []
        self.failure = None

    def refresh_connection(self, file_path):
        self.refreshed.append(file_path)

    def parse(self, file_path):
        self.parses.append(file_path)
        if self.failure is not None:
            raise self.failure
        bids = [
            HierarchyBidInfo(uid=uid, name=name)
            for uid, name in self.bids[file_path].items()
        ]
        return FileLoadResult(
            success=True,
            parsed_hierarchy=HierarchyFileEntry(file_path=file_path, orphan_bids=bids),
        )

    def load_bid_data(self, file_path, bid_uid):
        if bid_uid not in self.bids[file_path]:
            return BidLoadResult()
        return BidLoadResult(pages={"p": Page(uid="p", name=f"Page of {bid_uid}")})


class DatabaseChangesTests(unittest.TestCase):
    def setUp(self):
        logger = logging.getLogger("test.mcp_database_changes")
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        self.parser = FakeDatabaseParser()
        self.now = 1000.0
        self.service = McpReadService(
            FileProjectRepository(parser=self.parser, logger=logger),
            [
                McpDatabaseRef("db-1", "one.mdb", "One"),
                McpDatabaseRef("db-2", "two.mdb", "Two"),
            ],
            clock=lambda: self.now,
        )

    def bids(self, database_id="db-1"):
        return {bid.uid: bid.name for bid in self.service.list_bids(database_id)}

    def test_new_renamed_and_deleted_bids_are_seen_after_five_seconds(self):
        self.assertEqual(self.bids(), {"1": "Old name"})
        self.parser.bids["one.mdb"] = {"1": "New name", "2": "Added"}
        self.now += 4.9
        self.assertEqual(self.bids(), {"1": "Old name"})
        self.assertEqual(self.parser.parses, ["one.mdb"])
        self.now += 0.1
        self.assertEqual(self.bids(), {"1": "New name", "2": "Added"})
        self.assertEqual(self.service.get_bid_summary("db-1", "2").name, "Added")
        self.assertEqual(self.service.list_pages("db-1", "2")[0].name, "Page of 2")
        self.assertEqual(self.parser.parses, ["one.mdb"] * 2)
        self.assertEqual(self.parser.refreshed, ["one.mdb"])
        del self.parser.bids["one.mdb"]["1"]
        self.now += 5
        for read in (self.service.get_bid_summary, self.service.list_pages):
            with self.assertRaisesRegex(McpReadError, "^Unknown bid_uid: 1$"):
                read("db-1", "1")
        self.assertEqual(self.parser.parses, ["one.mdb"] * 3)

    def test_each_database_is_read_again_by_its_own_age(self):
        self.bids("db-1")
        self.now += 3
        self.bids("db-2")
        self.parser.bids = {"one.mdb": {"1": "A"}, "two.mdb": {"9": "B"}}
        self.now += 3
        self.assertEqual(self.bids("db-1"), {"1": "A"})
        self.assertEqual(self.bids("db-2"), {"9": "Other"})
        self.assertEqual(self.parser.parses, ["one.mdb", "two.mdb", "one.mdb"])
        self.now += 2
        self.assertEqual(self.bids("db-2"), {"9": "B"})

    def test_a_failed_second_read_is_an_error_until_a_read_succeeds(self):
        self.bids()
        self.parser.bids["one.mdb"] = {"1": "New name"}
        self.parser.failure = OSError("database is locked")
        self.now += 5
        for read in (
            self.bids,
            lambda: self.service.get_hierarchy("db-1"),
            lambda: self.service.list_pages("db-1", "1"),
            self.bids,
        ):
            with self.assertRaisesRegex(
                McpReadError, "^Failed to reload the database file"
            ):
                read()
        self.parser.failure = None
        self.assertEqual(self.bids(), {"1": "New name"})

    def test_a_slow_read_counts_its_age_from_its_end(self):
        self.bids()
        self.now += 5
        parse = self.parser.parse

        def slow_parse(file_path):
            self.now += 30
            return parse(file_path)

        self.parser.parse = slow_parse
        self.service.get_bid_summary("db-1", "1")
        self.assertEqual(len(self.parser.parses), 2)

    def test_parallel_requests_read_the_database_once(self):
        self.bids()
        self.now += 5
        parse, entered, release = (
            self.parser.parse,
            threading.Event(),
            threading.Event(),
        )

        def blocked_parse(file_path):
            entered.set()
            release.wait(10)
            return parse(file_path)

        self.parser.parse = blocked_parse
        results = []

        def request():
            try:
                results.append(self.bids())
            except McpReadError as exc:
                results.append(str(exc))

        threads = [threading.Thread(target=request) for _ in range(3)]
        for thread in threads:
            thread.start()
        self.assertTrue(entered.wait(10))
        release.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(results, [{"1": "Old name"}] * 3)
        self.assertEqual(len(self.parser.parses), 2)


class TakeoffLifecycleQuantityTests(unittest.TestCase):
    def test_mcp_quantity_count_includes_attachment_and_excludes_area_backout(self):
        repo = FakeProjectRepository()
        repo.bid_data.bid_conditions = self.conditions
        repo.bid_data.bid_takeoffs = self.takeoffs
        repo.bid_data.pages = {
            "page": Page(uid="page", name="Page", takeoffs=self.takeoffs)
        }
        service = McpReadService(repo, [McpDatabaseRef("db-1", repo.file_path, "Demo")])
        results = service.summarize_quantities("db-1", "bid-1")
        counts = {row.condition_uid: row.takeoff_count for row in results}
        self.assertEqual(counts, {"area": 1, "backout": 0, "attachment": 1})
        self.assertEqual(
            {row.condition_uid: row.quantity1 for row in results},
            {"area": 96.0, "backout": 0.0, "attachment": 1.0},
        )

    def setUp(self):
        self.conditions = {
            "area": Condition(
                uid="area",
                condition_type=Condition.TYPE_AREA,
                calc_type1=CALC_AREA,
                uom1=UOM_SQUARE_INCHES,
            ),
            "backout": Condition(
                uid="backout",
                condition_type=Condition.TYPE_AREA,
                calc_type1=CALC_AREA,
                uom1=UOM_SQUARE_INCHES,
            ),
            "attachment": Condition(
                uid="attachment",
                condition_type=Condition.TYPE_ATTACHMENT,
                width=2,
                depth=2,
                calc_type1=CALC_COUNT,
            ),
        }
        self.takeoffs = [
            Takeoff(
                uid="parent",
                condition_uid="area",
                page_uid="page",
                position=[0, 0, 10, 0, 10, 10, 0, 10],
            ),
            Takeoff(
                uid="hole",
                condition_uid="backout",
                page_uid="page",
                parent_uid="parent",
                position=[1, 1, 3, 1, 3, 3, 1, 3],
            ),
            Takeoff(
                uid="point",
                condition_uid="attachment",
                page_uid="page",
                parent_uid="parent",
                position=[5, 5],
            ),
        ]


class QuantityRuleTests(unittest.TestCase):
    def setUp(self):
        repo = FakeProjectRepository()
        area_kwargs = {
            "condition_type": Condition.TYPE_AREA,
            "calc_type1": CALC_AREA,
            "uom1": UOM_SQUARE_INCHES,
        }
        repo.bid_data.bid_conditions = {
            "slab": Condition(uid="slab", name="Slab", ref_no=1, **area_kwargs),
            "hidden": Condition(
                uid="hidden",
                name="Hidden",
                ref_no=2,
                layer_visible=False,
                **area_kwargs,
            ),
            "zero": Condition(
                uid="zero",
                name="Zero line",
                ref_no=3,
                condition_type=Condition.TYPE_LINEAR,
                calc_type1=CALC_LINEAR_LENGTH,
                uom1=UOM_LINEAR_FEET,
            ),
            "unused": Condition(uid="unused", name="Unused", ref_no=4, **area_kwargs),
        }
        square = [0, 0, 10, 0, 10, 10, 0, 10]
        repo.bid_data.bid_takeoffs = [
            Takeoff(uid="t1", condition_uid="slab", page_uid="page", position=square),
            Takeoff(
                uid="t2",
                condition_uid="slab",
                page_uid="page",
                parent_uid="t1",
                position=[1, 1, 3, 1, 3, 3, 1, 3],
            ),
            Takeoff(uid="t3", condition_uid="hidden", page_uid="page", position=square),
            Takeoff(
                uid="t4", condition_uid="zero", page_uid="page", position=[5, 5, 5, 5]
            ),
            Takeoff(
                uid="t5",
                condition_uid="slab",
                page_uid="page",
                position=[20, 20, 30, 20, 30, 30, 20, 30],
            ),
        ]
        repo.bid_data.pages = {
            "page": Page(uid="page", name="Page", takeoffs=repo.bid_data.bid_takeoffs)
        }
        repo.bid_data_by_uid["bid-1"] = repo.bid_data
        self.service = McpReadService(
            repo, [McpDatabaseRef("db-1", repo.file_path, "Demo")]
        )

    @staticmethod
    def rows(quantities):
        return {
            row.condition_uid: (row.quantity1, row.takeoff_count, row.hole_count)
            for row in quantities
        }

    EXPECTED: ClassVar[dict] = {
        "slab": (196.0, 2, 1),
        "hidden": (100.0, 1, 0),
        "zero": (0.0, 1, 0),
    }

    def test_summarize_quantities_counts_hidden_layers_and_reports_holes_separately(
        self,
    ):
        rows = self.rows(self.service.summarize_quantities("db-1", "bid-1"))
        self.assertEqual(rows, self.EXPECTED)

    def test_page_quantity_summary_follows_the_same_rule(self):
        rows = self.rows(
            self.service.get_page_quantity_summary("db-1", "bid-1", "page")
        )
        self.assertEqual(rows, self.EXPECTED)

    def test_bid_quantity_summary_lists_only_conditions_with_takeoffs(self):
        summary = self.service.get_bid_quantity_summary("db-1", "bid-1")
        self.assertEqual(summary.meta.total_count, 3)
        by_uid = {entry.condition.uid: entry for entry in summary.conditions}
        self.assertEqual(set(by_uid), set(self.EXPECTED))
        self.assertEqual(by_uid["hidden"].quantities[0].quantity1, 100.0)
        self.assertEqual(by_uid["hidden"].visible_takeoff_count, 0)
        self.assertEqual(by_uid["slab"].visible_takeoff_count, 2)
        self.assertFalse(by_uid["hidden"].zero_quantity)
        self.assertTrue(by_uid["zero"].zero_quantity)
        self.assertEqual(
            {uid: (e.takeoff_count, e.hole_count) for uid, e in by_uid.items()},
            {"slab": (2, 1), "hidden": (1, 0), "zero": (1, 0)},
        )

    def test_condition_summary_counts_holes_separately(self):
        summary = self.service.get_condition_summary("db-1", "bid-1", "slab")
        self.assertEqual((summary.takeoff_count, summary.hole_count), (2, 1))
        self.assertEqual(summary.visible_takeoff_count, 2)
        self.assertEqual(summary.quantities[0].quantity1, 196.0)
        hidden = self.service.get_condition_summary("db-1", "bid-1", "hidden")
        self.assertEqual(hidden.quantities[0].quantity1, 100.0)

    def test_structured_summary_agrees_with_the_quantity_tools(self):
        summary = self.service.get_summary("db-1", "bid-1")
        leaves = {}
        pending = list(summary.nodes)
        while pending:
            node = pending.pop()
            pending.extend(node.children)
            if node.kind == "condition":
                leaves[node.condition_uid] = node.values.quantity1
        expected = {uid: values[0] for uid, values in self.EXPECTED.items()}
        self.assertEqual(leaves, expected)

    def test_takeoff_listings_include_hidden_layers_and_reconcile_with_counts(self):
        listing = self.service.list_takeoffs("db-1", "bid-1")
        self.assertEqual(
            sum(count + holes for _q, count, holes in self.EXPECTED.values()),
            listing.meta.total_count,
        )
        by_uid = {item.uid: item for item in listing}
        self.assertFalse(by_uid["t3"].visible)
        self.assertEqual(
            {
                item.uid
                for item in self.service.list_takeoffs(
                    "db-1", "bid-1", visible_only=True
                )
            },
            {"t1", "t2", "t4", "t5"},
        )
        found = self.service.search_takeoffs("db-1", "bid-1", "hidden")
        self.assertEqual([item.uid for item in found], ["t3"])

    def test_zero_quantity_finder_counts_hole_only_conditions_as_having_takeoffs(self):
        backout = Condition(
            uid="backout",
            name="Backout",
            ref_no=5,
            condition_type=Condition.TYPE_AREA,
            calc_type1=CALC_AREA,
            uom1=UOM_SQUARE_INCHES,
        )
        repo = self.service._repository
        repo.bid_data.bid_conditions["backout"] = backout
        repo.bid_data.bid_takeoffs.append(
            Takeoff(
                uid="t5",
                condition_uid="backout",
                page_uid="page",
                parent_uid="t1",
                position=[4, 4, 6, 4, 6, 6, 4, 6],
            )
        )
        summary = self.service.get_bid_quantity_summary("db-1", "bid-1")
        by_uid = {entry.condition.uid: entry for entry in summary.conditions}
        self.assertEqual(
            (by_uid["backout"].takeoff_count, by_uid["backout"].hole_count), (0, 1)
        )
        zero = self.service.find_zero_quantity_conditions("db-1", "bid-1")
        self.assertIn("backout", [item.condition.uid for item in zero.conditions])


IDS = ("db-1", "bid-1")


class McpAnswerCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.repo = FakeProjectRepository()
        self.data = self.repo.bid_data
        self.pdf = FakePdfMetadataProvider()
        self.service = McpReadService(
            self.repo,
            [McpDatabaseRef("db-1", self.repo.file_path, "Demo")],
            pdf_metadata_provider=self.pdf,
        )

    def assert_row(self, row, expected):
        self.assertEqual(asdict(row), expected)

    def assert_part(self, row, **expected):
        values = asdict(row)
        self.assertEqual({key: values[key] for key in expected}, expected)


class McpPageAnswerTests(McpAnswerCase):
    ROW: ClassVar[dict] = {
        "uid": "page-1",
        "name": "A101",
        "sheet_no": "S-101",
        "sequence": 10,
        "folder_uid": "folder-9",
        "image_basename": "A.pdf",
        "image_path_status": "configured",
        "is_pdf": True,
        "page_index": 3,
        "width_pts": 480.0,
        "height_pts": 720.0,
        "scale_factor1": 0.125,
        "scale_factor2": 12.0,
        "rotation": 90,
        "layer_visible": False,
        "overlay_basename": None,
        "overlay_path_status": "not_configured",
        "has_overlay": False,
        "source_kind": "main",
        "page_width": 480.0,
        "page_height": 720.0,
        "pdf_metadata_status": "not_requested",
        "pdf_page_count": 0,
        "media_width_pts": 0.0,
        "media_height_pts": 0.0,
        "crop_width_pts": 0.0,
        "crop_height_pts": 0.0,
        "intrinsic_rotation": 0,
        "has_embedded_text": False,
        "text_run_count": 0,
        "character_count": 0,
        "snap_line_count": 0,
        "snap_point_count": 0,
        "overlay_kind": "not_configured",
        "overlay_transform_summary": None,
        "takeoff_count": 2,
    }

    def setUp(self):
        super().setUp()
        self.page = self.data.pages["page-1"]
        self.page.image_path = "//server/jobs/A.pdf"
        self.page.overlay_image_path = None
        self.page.folder_uid = "folder-9"
        self.page.page_index = 3
        self.page.width_pts, self.page.height_pts = 480.0, 720.0
        self.page.scale_factor1, self.page.scale_factor2 = 0.125, 12.0
        self.page.rotation = 90
        self.page.layer_visible = False
        self.data.pages = {"page-1": self.page}

    def test_a_listed_page_has_every_model_value_and_no_pdf_read(self):
        self.assert_row(self.service.list_pages(*IDS)[0], self.ROW)
        self.assertEqual(self.pdf.calls, [])

    def test_page_metadata_adds_every_value_of_the_pdf(self):
        self.pdf.get_page_info = lambda path, index: PdfPageInfoDto(
            status="ok" if (path, index) == ("//server/jobs/A.pdf", 3) else "missing",
            page_count=9,
            effective_width_pts=101.0,
            effective_height_pts=102.0,
            media_width_pts=103.0,
            media_height_pts=104.0,
            crop_width_pts=105.0,
            crop_height_pts=106.0,
            intrinsic_rotation=270,
        )
        self.pdf.get_text_runs = lambda _path, _index: [
            PdfTextRunDto("Door", 0, 0, 1, 1),
            PdfTextRunDto(None, 0, 0, 1, 1),
            PdfTextRunDto("Wall 2", 0, 0, 1, 1),
        ]
        self.pdf.get_vector_segments = lambda _path, _index: [
            PdfVectorSegmentDto(0, 0, 5, 5),
            PdfVectorSegmentDto(5, 5, 9, 0),
        ]
        self.assert_row(
            self.service.get_page_metadata(*IDS, "page-1"),
            {
                **self.ROW,
                "page_width": 101.0,
                "page_height": 102.0,
                "pdf_metadata_status": "ok",
                "pdf_page_count": 9,
                "media_width_pts": 103.0,
                "media_height_pts": 104.0,
                "crop_width_pts": 105.0,
                "crop_height_pts": 106.0,
                "intrinsic_rotation": 270,
                "has_embedded_text": True,
                "text_run_count": 3,
                "character_count": 10,
                "snap_line_count": 2,
                "snap_point_count": 3,
            },
        )

    def test_the_kind_of_a_page_follows_its_main_and_overlay_files(self):
        transform = {
            "offset_x": 1.5,
            "offset_y": 2.5,
            "rotation": 0.75,
            "deskew_rotation": 0.5,
            "scale": 0.0,
            "rect_x": 0.0,
            "rect_y": 0.0,
            "rect_width": 306.0,
            "rect_height": 396.0,
            "resized": False,
        }
        self.page.width_pts = 0.0
        on, off = "configured", "not_configured"
        for main, overlay, kind, is_pdf, states, overlay_kind in (
            ("C:/a/m.pdf", None, "main", True, (on, off), off),
            ("C:/a/m.tif", None, "main", False, (on, off), off),
            (None, "C:/a/o.pdf", "overlay", False, (off, on), "pdf"),
            ("C:/a/m.pdf", "C:/a/o.tif", "composite", True, (on, on), "raster"),
            (None, None, "blank", False, (off, off), off),
        ):
            with self.subTest(main=main, overlay=overlay):
                self.page.image_path, self.page.overlay_image_path = main, overlay
                expected = {
                    "source_kind": kind,
                    "is_pdf": is_pdf,
                    "image_basename": main and main[5:],
                    "image_path_status": states[0],
                    "has_overlay": bool(overlay),
                    "overlay_basename": overlay and overlay[5:],
                    "overlay_path_status": states[1],
                    "overlay_kind": overlay_kind,
                    "overlay_transform_summary": transform if overlay else None,
                }
                self.assert_part(self.service.list_pages(*IDS)[0], **expected)
                self.assert_part(
                    self.service.get_page_overlay_summary(*IDS, "page-1"), **expected
                )
                self.assert_part(
                    self.service.get_page_context(*IDS, "page-1"),
                    status="ok",
                    database_id="db-1",
                    bid_uid="bid-1",
                    page_label="A101",
                    sheet_name="A101",
                    source_file_name=main[5:] if main else "",
                    has_pdf_source=is_pdf,
                    has_overlay=bool(overlay),
                    page_text_status="deferred",
                )

    def test_the_overlay_summary_is_complete(self):
        self.page.width_pts, self.page.height_pts = 720.0, 480.0
        self.page.rotation = 0
        self.page.overlay_image_path = "//server/jobs/O.pdf"
        self.page.overlay_rect = (3.0, 4.0, 960.0, 640.0)
        self.page.overlay_resized = True
        self.page.image_show_mode = 2
        self.assert_row(
            self.service.get_page_overlay_summary(*IDS, "page-1"),
            {
                "status": "ok",
                "database_id": "db-1",
                "bid_uid": "bid-1",
                "page_uid": "page-1",
                "page_name": "A101",
                "sheet_no": "S-101",
                "source_kind": "composite",
                "image_basename": "A.pdf",
                "image_path_status": "configured",
                "is_pdf": True,
                "has_overlay": True,
                "overlay_basename": "O.pdf",
                "overlay_path_status": "configured",
                "overlay_kind": "pdf",
                "show_mode": 2,
                "show_original": True,
                "show_overlay": True,
                "overlay_transform_summary": {
                    "offset_x": 1.5,
                    "offset_y": 2.5,
                    "rotation": 0.75,
                    "deskew_rotation": 0.5,
                    "scale": 1.0,
                    "rect_x": 3.0,
                    "rect_y": 4.0,
                    "rect_width": 960.0,
                    "rect_height": 640.0,
                    "resized": True,
                },
            },
        )

    def test_the_show_mode_says_which_images_are_shown(self):
        for overlay, expected in (
            ("C:/a/o.pdf", [(0, True, False), (1, False, True), (2, True, True)]),
            (None, [(0, True, False), (1, False, False), (2, True, False)]),
        ):
            self.page.overlay_image_path = overlay
            rows = []
            for mode in (0, 1, 2):
                self.page.image_show_mode = mode
                row = self.service.get_page_overlay_summary(*IDS, "page-1")
                rows.append((row.show_mode, row.show_original, row.show_overlay))
            with self.subTest(overlay=overlay):
                self.assertEqual(rows, expected)
                self.assertEqual(row.status, "ok" if overlay else "not_configured")

    def test_an_overlay_is_always_read_at_its_first_page(self):
        self.page.page_index = 7
        self.page.overlay_image_path = r"C:\plans\A101-overlay.pdf"
        summary = self.service.get_page_pdf_text_summary(
            *IDS, "page-1", source="overlay"
        )
        self.assertEqual(summary.runs[0].snippet, "Overlay note")
        self.assertEqual({index for *_call, index in self.pdf.calls}, {0})
        self.pdf.calls.clear()
        self.page.overlay_image_path = None
        summary = self.service.get_page_pdf_text_summary(
            *IDS, "page-1", source="overlay"
        )
        self.assertEqual(
            (summary.status, summary.source, summary.source_status, summary.runs),
            ("not_configured", "overlay", "not_configured", []),
        )
        self.assertEqual(self.pdf.calls, [])


class McpConditionAndTakeoffAnswerTests(McpAnswerCase):
    SQUARE: ClassVar[list] = [0, 0, 120, 0, 120, 120, 0, 120]
    CONDITION: ClassVar[dict] = {
        "uid": "slab",
        "name": "Slab",
        "condition_type": 1,
        "condition_type_name": "area",
        "ref_no": 7,
        "folder_uid": "folder-1",
        "layer_uid": "layer-2",
        "layer_visible": False,
        "cdn_type_uid": "type-a",
        "cdn_type_name": "Type A",
        "uom1": 5,
        "uom2": 2,
        "uom3": 8,
        "uom1_label": "SF",
        "uom2_label": "LF",
        "uom3_label": "CF",
        "notes": "Pour 1",
    }
    QUANTITY: ClassVar[dict] = {
        "condition_uid": "slab",
        "condition_name": "Slab",
        "ref_no": 7,
        "quantity1": 100.0,
        "quantity2": 40.0,
        "quantity3": 50.0,
        "uom1": 5,
        "uom2": 2,
        "uom3": 8,
        "uom1_label": "SF",
        "uom2_label": "LF",
        "uom3_label": "CF",
        "takeoff_count": 1,
        "hole_count": 0,
    }

    def setUp(self):
        super().setUp()
        self.slab = Condition(
            uid="slab",
            name="Slab",
            condition_type=Condition.TYPE_AREA,
            thickness=6.0,
            calc_type1=CALC_AREA,
            calc_type2=CALC_AREA_PERIMETER,
            calc_type3=CALC_AREA_VOLUME,
            uom1=UOM_SQUARE_FEET,
            uom2=UOM_LINEAR_FEET,
            uom3=UOM_CUBIC_FEET,
            ref_no=7,
            folder_uid="folder-1",
            layer_uid="layer-2",
            layer_visible=False,
            cdn_type_uid="type-a",
            cdn_type_name="Type A",
            notes="Pour 1",
            color_fill=255,
            pattern=3,
        )
        self.floor = Takeoff(
            uid="floor",
            condition_uid="slab",
            page_uid="page-1",
            area_uid="area-1",
            position=list(self.SQUARE),
        )

    def use_slab_only(self):
        self.data.bid_conditions = {"slab": self.slab}
        self.data.bid_takeoffs = [self.floor]
        self.data.pages["page-1"].takeoffs = [self.floor]
        self.data.pages["page-2"].takeoffs = []

    def test_condition_and_quantity_rows_are_complete(self):
        self.use_slab_only()
        self.assert_row(self.service.list_conditions(*IDS)[0], self.CONDITION)
        self.assert_row(self.service.summarize_quantities(*IDS)[0], self.QUANTITY)

    def test_a_summary_condition_node_is_complete(self):
        self.use_slab_only()
        for group_by_type in (True, False):
            with self.subTest(group_by_type=group_by_type):
                nodes = self.service.get_summary(
                    *IDS, group_by_page=True, group_by_type=group_by_type
                ).nodes
                path = []
                while nodes:
                    self.assertEqual(len(nodes), 1)
                    self.assertEqual(nodes[0].child_count, len(nodes[0].children))
                    node, nodes = nodes[0], nodes[0].children
                    path.append(
                        (node.kind, node.group_level, node.label, node.folder_uid)
                    )
                type_level = [("group", "type", "Type A", "")] if group_by_type else []
                self.assertEqual(
                    path[:-1],
                    [
                        ("folder", "", "Foundation", "folder-1"),
                        ("group", "page", "A101", ""),
                        *type_level,
                        ("group", "area", "Level One Deck", ""),
                    ],
                )
                self.assert_row(
                    node,
                    {
                        "kind": "condition",
                        "label": "",
                        "condition_uid": "slab",
                        "folder_uid": "",
                        "group_level": "",
                        "folder_path": ["Foundation"],
                        "page": "A101",
                        "type_name": "Type A",
                        "area": "Level One Deck",
                        "values": {
                            "number": "7",
                            "name": "Slab",
                            "type_name": "Type A",
                            "height": "",
                            "height_inches": 0.0,
                            "area": "",
                            "quantity1": 100.0,
                            "uom1": 5,
                            "uom1_label": "SF",
                            "quantity2": 40.0,
                            "uom2": 2,
                            "uom2_label": "LF",
                            "quantity3": 50.0,
                            "uom3": 8,
                            "uom3_label": "CF",
                            "notes": "Pour 1",
                        },
                        "children": [],
                        "child_count": 0,
                        "copyable": True,
                        "deletable": True,
                        "layer_visible": False,
                        "color_fill": 255,
                        "pattern": 3,
                    },
                )

    def test_without_area_grouping_the_values_of_a_condition_name_its_area(self):
        self.use_slab_only()
        (folder,) = self.service.get_summary(
            *IDS, group_by_type=False, group_by_area=False
        ).nodes
        (node,) = folder.children
        self.assertEqual(
            (node.condition_uid, node.area, node.values.area),
            ("slab", "Level One Deck", "Level One Deck"),
        )

    def test_condition_types_are_named(self):
        for type_value, name in (
            (0, "linear"),
            (1, "area"),
            (2, "count"),
            (3, "attachment"),
            (9, "unknown"),
        ):
            with self.subTest(type_value=type_value):
                self.data.bid_conditions = {
                    "c": Condition(uid="c", condition_type=type_value)
                }
                self.assertEqual(
                    self.service.list_conditions(*IDS)[0].condition_type_name, name
                )

    def test_takeoff_rows_are_complete_and_name_only_what_exists(self):
        self.data.bid_conditions["slab"] = self.slab
        hole = Takeoff(
            uid="hole",
            condition_uid="slab",
            page_uid="page-1",
            area_uid="area-2",
            parent_uid="floor",
            position=[1.0, 1.0, 5.0, 1.0, 5.0, 5.0, 1.0, 5.0],
            rotation=0.5,
            curve=0,
            is_negative=True,
        )
        lost = Takeoff(
            uid="lost",
            condition_uid="gone",
            page_uid="page-gone",
            area_uid="area-gone",
            position=[1.0, 2.0],
        )
        self.data.bid_takeoffs = [hole, lost]
        rows = self.service.list_takeoffs(*IDS, include_geometry=True)
        expected = {
            "uid": "hole",
            "condition_uid": "slab",
            "condition_name": "Slab",
            "page_uid": "page-1",
            "page_name": "A101",
            "area_uid": "area-2",
            "area_name": "Nested Area",
            "parent_uid": "floor",
            "is_hole": True,
            "is_negative": True,
            "visible": False,
            "rotation": 0.5,
            "curve": 0,
            "point_count": 4,
            "position": [1.0, 1.0, 5.0, 1.0, 5.0, 5.0, 1.0, 5.0],
        }
        self.assert_row(rows[0], expected)
        self.assert_row(
            rows[1],
            {
                "uid": "lost",
                "condition_uid": "gone",
                "condition_name": "",
                "page_uid": "page-gone",
                "page_name": "",
                "area_uid": "area-gone",
                "area_name": None,
                "parent_uid": "0",
                "is_hole": False,
                "is_negative": False,
                "visible": True,
                "rotation": 0.0,
                "curve": -1,
                "point_count": 1,
                "position": [1.0, 2.0],
            },
        )
        found = self.service.search_takeoffs(*IDS, "hole")
        self.assertEqual(
            [asdict(row) for row in found], [{**expected, "position": None}]
        )
        found = self.service.search_takeoffs(*IDS, "gone")
        self.assertEqual([row.uid for row in found], ["lost"])

    def test_takeoff_filters_leave_out_the_rows_of_other_pages_and_conditions(self):
        self.data.bid_takeoffs.append(
            Takeoff(uid="takeoff-4", condition_uid="cond-2", page_uid="page-1")
        )
        for filters, expected in (
            ({}, ["takeoff-1", "takeoff-2", "takeoff-hidden", "takeoff-4"]),
            ({"page_uid": "page-1"}, ["takeoff-1", "takeoff-2", "takeoff-4"]),
            ({"condition_uid": "cond-2"}, ["takeoff-hidden", "takeoff-4"]),
            ({"page_uid": "page-1", "condition_uid": "cond-2"}, ["takeoff-4"]),
        ):
            with self.subTest(filters=filters):
                rows = self.service.list_takeoffs(*IDS, **filters)
                self.assertEqual([row.uid for row in rows], expected)
                rows = self.service.search_takeoffs(*IDS, "count", **filters)
                self.assertEqual([row.uid for row in rows], expected)

    def test_a_page_name_finds_the_takeoffs_of_that_page(self):
        for name, expected in (
            ("a101", ["takeoff-1", "takeoff-2"]),
            ("A102", ["takeoff-hidden"]),
            ("A103", []),
        ):
            with self.subTest(name=name):
                rows = self.service.search_takeoffs(*IDS, name)
                self.assertEqual([row.uid for row in rows], expected)

    def test_unknown_ids_are_refused_by_name(self):
        service = self.service
        for prefix, reads in (
            (
                "page",
                (
                    service.get_page_metadata,
                    service.get_page_context,
                    service.get_page_markups_summary,
                    service.get_page_overlay_summary,
                    service.get_page_quantity_summary,
                    service.list_named_views,
                    service.list_hotlinks,
                ),
            ),
            ("condition", (service.get_condition_summary,)),
            ("area", (service.get_area_summary,)),
        ):
            for read in reads:
                with (
                    self.subTest(read=read.__name__),
                    self.assertRaisesRegex(
                        McpReadError, f"^Unknown {prefix}_uid: nope$"
                    ),
                ):
                    read(*IDS, "nope")
        with self.assertRaisesRegex(McpReadError, "^Unknown condition_uid: nope$"):
            service.list_takeoffs(*IDS, condition_uid="nope")
        with self.assertRaisesRegex(McpReadError, "^Unknown PDF source: other$"):
            service.get_page_pdf_text_summary(*IDS, "page-1", source="other")


class McpBidAnswerTests(McpAnswerCase):
    BID: ClassVar[dict] = {
        "uid": "bid-1",
        "name": "Bid One",
        "project_uid": "project-1",
        "project_name": "Project One",
        "bid_no": 12,
        "job_id": "J-7",
        "status": "Open",
        "estimator": "Est",
        "page_count": 2,
        "condition_count": 3,
        "selected_page_uid": None,
    }

    def setUp(self):
        super().setUp()
        entry = self.repo.hierarchy.loaded_files[0]
        project = entry.bid_projects["project-1"]
        project.description = "First tower"
        bid = project.bids[0]
        bid.bid_no, bid.job_id, bid.condition_count = 12, "J-7", 3
        bid.status, bid.estimator = "Open", "Est"
        entry.bid_projects["project-2"] = HierarchyProjectInfo(
            name="Project Two", bids=[HierarchyBidInfo(uid="bid-2", name="Bid Two")]
        )
        entry.orphan_bids = [
            HierarchyBidInfo(uid="bid-3", name="Orphan"),
            HierarchyBidInfo(uid="bid-4", name="Second orphan"),
        ]

    def test_bid_and_project_rows_are_complete(self):
        self.assert_row(
            self.service.list_bids("db-1", project_uid="project-1")[0], self.BID
        )
        self.assert_row(
            self.service.get_bid_summary(*IDS),
            {**self.BID, "selected_page_uid": "page-2"},
        )
        self.assert_row(
            self.service.list_projects("db-1")[0],
            {
                "uid": "project-1",
                "name": "Project One",
                "description": "First tower",
                "bid_count": 1,
            },
        )

    def test_a_project_lists_only_its_own_bids(self):
        for project_uid, expected in (
            ("project-1", ["bid-1"]),
            ("project-2", ["bid-2"]),
            (None, ["bid-1", "bid-2", "bid-3", "bid-4"]),
        ):
            with self.subTest(project_uid=project_uid):
                bids = self.service.list_bids("db-1", project_uid=project_uid)
                self.assertEqual([bid.uid for bid in bids], expected)

    def test_a_bid_without_a_project_is_found_and_an_unknown_one_is_refused(self):
        self.assert_part(
            self.service.get_bid_summary("db-1", "bid-4"),
            uid="bid-4",
            name="Second orphan",
            project_uid=None,
            project_name=None,
        )
        with self.assertRaisesRegex(McpReadError, "^Unknown bid_uid: bid-9$"):
            self.service.get_bid_summary("db-1", "bid-9")

    def test_the_hierarchy_has_the_projects_and_then_the_orphan_bids(self):
        for limit, projects, orphans in (
            (1, ["project-1"], []),
            (3, ["project-1", "project-2"], ["bid-3"]),
            (9, ["project-1", "project-2"], ["bid-3", "bid-4"]),
        ):
            with self.subTest(limit=limit):
                hierarchy = self.service.get_hierarchy("db-1", limit=limit)
                self.assertEqual([row.uid for row in hierarchy.projects], projects)
                self.assertEqual([row.uid for row in hierarchy.orphan_bids], orphans)
                self.assert_row(
                    hierarchy.database,
                    {
                        "database_id": "db-1",
                        "display_name": "Demo",
                        "basename": "demo.mdb",
                        "path_status": "checked",
                        "exists": True,
                    },
                )


class McpLimitAnswerTests(McpAnswerCase):
    def test_a_huge_limit_is_the_published_maximum(self):
        for limit, answer in (
            (250, self.service.get_page_markups_summary(*IDS, "page-1", limit=99999)),
            (5000, self.service.get_summary(*IDS, limit=99999)),
            (
                5000,
                self.service.compare_bids_by_ref_no(
                    "db-1", "bid-1", "bid-1", limit=99999
                ),
            ),
        ):
            with self.subTest(type(answer).__name__):
                self.assertEqual(answer.meta.limit, limit)

    def test_a_summary_returns_as_many_nodes_as_the_limit_allows(self):
        def count(nodes):
            return sum(1 + count(node.children) for node in nodes)

        self.data.bid_takeoffs.append(
            Takeoff("t", "cond-3", "page-1", "area-2", position=[0, 0, 5, 0])
        )
        total = 9
        for limit in range(1, total + 2):
            with self.subTest(limit=limit):
                summary = self.service.get_summary(*IDS, limit=limit)
                returned = min(limit, total)
                self.assertEqual(count(summary.nodes), returned)
                self.assertEqual(summary.total_node_count, total)
                self.assertEqual(
                    asdict(summary.meta),
                    {
                        "limit": limit,
                        "returned_count": returned,
                        "total_count": total,
                        "truncated": limit < total,
                        "has_more": limit < total,
                    },
                )

    def test_scope_gaps_fill_the_limit_category_by_category(self):
        self.data.bid_takeoffs += [
            Takeoff(uid="no-page", condition_uid="cond-1", page_uid="gone"),
            Takeoff(uid="no-condition", condition_uid="gone", page_uid="page-1"),
        ]
        for takeoff in self.data.bid_takeoffs:
            takeoff.position = [1.0, 2.0]
        rows = ["page-3", "cond-3", "no-page", "no-condition"]
        for limit in range(1, 6):
            with self.subTest(limit=limit):
                gaps = self.service.review_scope_gaps(*IDS, limit=limit)
                categories = (
                    gaps.pages_without_takeoffs,
                    gaps.conditions_without_takeoffs,
                    gaps.takeoffs_missing_pages,
                    gaps.takeoffs_missing_conditions,
                )
                self.assertEqual(
                    [[row.uid for row in category] for category in categories],
                    [[uid] if index < limit else [] for index, uid in enumerate(rows)],
                )
                self.assertEqual(
                    asdict(gaps.meta),
                    {
                        "limit": limit,
                        "returned_count": min(limit, 4),
                        "total_count": 4,
                        "truncated": limit < len(rows),
                        "has_more": limit < len(rows),
                    },
                )
        self.assertEqual(
            [row.position for category in categories[2:] for row in category],
            [None] * 2,
        )


class McpMarkupAndLinkAnswerTests(McpAnswerCase):
    def markups(self, page_uid="page-1"):
        return self.service.get_page_markups_summary(*IDS, page_uid)

    def test_every_kind_of_markup_is_counted(self):
        self.data.bid_annotations += [
            BidAnnotation(uid=uid, annotation_type=kind, page_uid="page-1", visible=on)
            for uid, kind, on in (
                ("callout-1", "callout", True),
                ("callout-2", "callout", False),
                ("hotlink-2", "hotlink", True),
                ("cloud-1", "cloud", True),
            )
        ]
        self.assert_part(
            self.markups(),
            page_name="A101",
            sheet_no="S-101",
            total_markup_count=7,
            visible_markup_count=6,
            dimension_count=1,
            text_annotation_count=1,
            callout_count=2,
            hotlink_count=1,
            named_view_count=1,
            counts_by_type={
                "callout": 2,
                "cloud": 1,
                "dimension": 1,
                "hotlink": 1,
                "namedview": 1,
                "text": 1,
            },
        )
        self.assert_part(
            self.markups("page-3"),
            status="empty",
            total_markup_count=0,
            visible_markup_count=0,
            dimension_count=0,
            text_annotation_count=0,
            callout_count=0,
            hotlink_count=0,
            named_view_count=0,
            counts_by_type={},
            samples=[],
        )

    def test_markup_samples_are_complete(self):
        base = {"layer_uid": "layer-2", "color": "#00ff00", "width": 2.5}
        no_box = dict.fromkeys(
            ("bbox_left", "bbox_top", "bbox_right", "bbox_bottom", "length")
        )
        no_text = {"text_snippet": "", "text_character_count": 0}
        for annotation, expected in (
            (
                BidAnnotation(
                    uid="d",
                    annotation_type="dimension",
                    page_uid="page-1",
                    position=[10.0, 20.0, 13.0, 24.0, 0.5],
                    properties={
                        "BidTakeoffFromUID": "takeoff-1",
                        "BidTakeoffToUID": "takeoff-2",
                        "Text": "not shown",
                    },
                    visible=False,
                    **base,
                ),
                {
                    **no_box,
                    **no_text,
                    "visible": False,
                    "point_count": 2,
                    "length": 5.0,
                    "linked_takeoff_count": 2,
                },
            ),
            (
                BidAnnotation(
                    uid="r",
                    annotation_type="rect",
                    page_uid="page-1",
                    position=[7.0, 9.0, 4.0, 5.0],
                    properties={"BidTakeoffToUID": "takeoff-2"},
                    **base,
                ),
                {
                    **no_text,
                    "visible": True,
                    "point_count": 2,
                    "bbox_left": 4.0,
                    "bbox_top": 5.0,
                    "bbox_right": 7.0,
                    "bbox_bottom": 9.0,
                    "length": 5.0,
                    "linked_takeoff_count": 1,
                },
            ),
            (
                BidAnnotation(
                    uid="c",
                    annotation_type="callout",
                    page_uid="page-1",
                    properties={"Text": "See detail"},
                    **base,
                ),
                {
                    **no_box,
                    "visible": True,
                    "point_count": 0,
                    "text_snippet": "See detail",
                    "text_character_count": 10,
                    "linked_takeoff_count": 0,
                },
            ),
        ):
            with self.subTest(annotation.annotation_type):
                self.data.bid_annotations = [annotation]
                self.assert_row(
                    self.markups().samples[0],
                    {
                        "uid": annotation.uid,
                        "annotation_type": annotation.annotation_type,
                        **base,
                        **expected,
                    },
                )

    def test_named_views_and_hotlinks_are_complete_and_filtered_by_page(self):
        self.data.bid_annotations += [
            BidAnnotation(
                uid="view-2",
                annotation_type="namedview",
                page_uid="page-2",
                position=[2.0, 3.0, 8.0, 3.0, 8.0, 7.0, 2.0, 7.0],
                properties={"Text": "Stair"},
            ),
            BidAnnotation(
                uid="hotlink-2",
                annotation_type="hotlink",
                page_uid="page-1",
                layer_uid="layer-2",
                visible=False,
            ),
        ]
        views = {
            "view-1": {
                "uid": "view-1",
                "page_uid": "page-1",
                "page_name": "A101",
                "name": "Lobby Detail",
                "min_x": 0.0,
                "min_y": 0.0,
                "max_x": 10.0,
                "max_y": 5.0,
                "center_x": 5.0,
                "center_y": 2.5,
                "width": 10.0,
                "height": 5.0,
            },
            "view-2": {
                "uid": "view-2",
                "page_uid": "page-2",
                "page_name": "A102",
                "name": "Stair",
                "min_x": 2.0,
                "min_y": 3.0,
                "max_x": 8.0,
                "max_y": 7.0,
                "center_x": 5.0,
                "center_y": 5.0,
                "width": 6.0,
                "height": 4.0,
            },
        }
        links = {
            "hotlink-1": {
                "uid": "hotlink-1",
                "page_uid": "page-2",
                "page_name": "A102",
                "layer_uid": "layer-1",
                "visible": True,
                "target_named_view_uid": "view-1",
                "target_named_view_name": "Lobby Detail",
                "target_page_uid": "page-1",
                "target_page_name": "A101",
            },
            "hotlink-2": {
                "uid": "hotlink-2",
                "page_uid": "page-1",
                "page_name": "A101",
                "layer_uid": "layer-2",
                "visible": False,
                "target_named_view_uid": None,
                "target_named_view_name": "",
                "target_page_uid": None,
                "target_page_name": "",
            },
        }
        for page_uid, view_uids, link_uids in (
            (None, ["view-1", "view-2"], ["hotlink-1", "hotlink-2"]),
            ("page-1", ["view-1"], ["hotlink-2"]),
            ("page-2", ["view-2"], ["hotlink-1"]),
            ("page-3", [], []),
        ):
            with self.subTest(page_uid=page_uid):
                rows = self.service.list_named_views(*IDS, page_uid=page_uid)
                self.assertEqual(
                    [asdict(row) for row in rows], [views[uid] for uid in view_uids]
                )
                rows = self.service.list_hotlinks(*IDS, page_uid=page_uid)
                self.assertEqual(
                    [asdict(row) for row in rows], [links[uid] for uid in link_uids]
                )

    def test_views_and_links_on_a_deleted_page_have_an_empty_page_name(self):
        del self.data.pages["page-1"], self.data.pages["page-2"]
        self.assertEqual(
            [(row.uid, row.page_name) for row in self.service.list_named_views(*IDS)],
            [("view-1", "")],
        )
        self.assert_part(
            self.service.list_hotlinks(*IDS)[0],
            page_name="",
            target_named_view_uid="view-1",
            target_page_uid="page-1",
            target_page_name="",
        )


class McpSelectionAnswerTests(McpAnswerCase):
    ANSWER: ClassVar[dict] = {"database_id": "db-1", "bid_uid": "bid-1"}

    @staticmethod
    def meta(limit, returned, total):
        return {
            "limit": limit,
            "returned_count": returned,
            "total_count": total,
            "truncated": returned < total,
            "has_more": returned < total,
        }

    def test_selected_takeoff_answers_are_complete(self):
        nothing = {
            **self.ANSWER,
            "selected_takeoff_count": 0,
            "missing_takeoff_uids": [],
            "takeoffs": [],
            "quantities": [],
            "pages": [],
            "condition_uids": [],
        }
        for uids, limit, expected in (
            (
                [],
                500,
                {
                    "status": "no_selection",
                    "message": MCP_READ_SERVICE_MESSAGE_NO_TAKEOFFS_ARE_SELECTED_IN_THE,
                    "meta": self.meta(500, 0, 0),
                },
            ),
            (
                ["x"],
                500,
                {
                    "status": "stale_selection",
                    "message": MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTED_TAKEOFF_IDS_WERE,
                    "meta": self.meta(500, 1, 1),
                    "missing_takeoff_uids": ["x"],
                },
            ),
            (
                ["x", "y"],
                1,
                {
                    "status": "truncated",
                    "message": MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTION_CONTAINS_UNIQUE_TAKEOFF.format(
                        total_count=2, returned_count=1
                    ),
                    "meta": self.meta(1, 1, 2),
                    "missing_takeoff_uids": ["x"],
                },
            ),
        ):
            with self.subTest(expected["status"]):
                self.assert_row(
                    self.service.get_selected_takeoffs_summary(*IDS, uids, limit=limit),
                    {**nothing, **expected},
                )
        summary = self.service.get_selected_takeoffs_summary(
            *IDS, ["takeoff-hidden", "takeoff-1"]
        )
        self.assert_part(
            summary,
            **self.ANSWER,
            status="ok",
            message="",
            meta=self.meta(500, 2, 2),
            selected_takeoff_count=2,
            condition_uids=["cond-1", "cond-2"],
            pages=[
                {
                    "page_uid": uid,
                    "page_name": name,
                    "takeoff_count": 1,
                    "visible_takeoff_count": visible,
                }
                for uid, name, visible in (("page-1", "A101", 1), ("page-2", "A102", 0))
            ],
        )
        self.assertEqual([row.position for row in summary.takeoffs], [None, None])
        summary = self.service.get_selected_takeoffs_summary(
            *IDS, ["takeoff-2", "takeoff-1"], limit=1
        )
        self.assert_part(
            summary,
            status="truncated",
            message=MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTION_CONTAINS_UNIQUE_TAKEOFF.format(
                total_count=2, returned_count=1
            ),
            meta=self.meta(1, 1, 2),
        )
        self.assertEqual([row.uid for row in summary.takeoffs], ["takeoff-2"])

    def test_selected_page_answers_are_complete(self):
        nothing = {
            **self.ANSWER,
            "active_view": "3d",
            "active_page_uid": "page-1",
            "selected_page_uids": [],
            "missing_page_uids": [],
            "pages": [],
        }
        for uids, limit, expected in (
            (
                [],
                500,
                {
                    "status": "no_selection",
                    "message": MCP_READ_SERVICE_MESSAGE_NO_PAGES_ARE_SELECTED_FOR_THE,
                    "meta": self.meta(500, 0, 0),
                },
            ),
            (
                ["x"],
                500,
                {
                    "status": "stale_selection",
                    "message": MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTED_PAGE_IDS_WERE,
                    "meta": self.meta(500, 1, 1),
                    "missing_page_uids": ["x"],
                },
            ),
            (
                ["x", "y"],
                1,
                {
                    "status": "truncated",
                    "message": MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTION_CONTAINS_UNIQUE_PAGE.format(
                        total_count=2, returned_count=1
                    ),
                    "meta": self.meta(1, 1, 2),
                    "missing_page_uids": ["x"],
                },
            ),
        ):
            with self.subTest(expected["status"]):
                self.assert_row(
                    self.service.get_selected_pages_summary(
                        *IDS, uids, "3d", "page-1", limit=limit
                    ),
                    {**nothing, **expected},
                )
        self.assert_part(
            self.service.get_selected_pages_summary(*IDS, ["page-2"], "2d", "page-2"),
            **self.ANSWER,
            status="ok",
            message="",
            meta=self.meta(500, 1, 1),
            active_view="2d",
            active_page_uid="page-2",
            selected_page_uids=["page-2"],
        )
        self.assert_part(
            self.service.get_selected_pages_summary(
                *IDS, ["page-2", "page-1"], limit=1
            ),
            status="truncated",
            message=MCP_READ_SERVICE_MESSAGE_THE_LIVE_SELECTION_CONTAINS_UNIQUE_PAGE.format(
                total_count=2, returned_count=1
            ),
            meta=self.meta(1, 1, 2),
            selected_page_uids=["page-2"],
        )


class McpPdfContentAnswerTests(McpAnswerCase):
    def test_lines_have_a_length_and_a_direction(self):
        cases = (
            ((5, 5, 5, 5), 0.0, "point"),
            ((1, 2, 4, 6), 5.0, "diagonal"),
            ((10, 5, 7, 5), 3.0, "horizontal"),
            ((10, 5, 0, 6), 101**0.5, "horizontal"),
            ((5, 9, 5, 5), 4.0, "vertical"),
            ((1, 1, 2, 2), 2**0.5, "diagonal"),
            ((2, 1, 1, 2), 2**0.5, "diagonal"),
            ((0, 0, 100, 36.397), 106.418, "other"),
        )
        self.pdf.get_vector_segments = lambda _path, _index: [
            PdfVectorSegmentDto(*line) for line, _length, _direction in cases
        ]
        rows = self.service.get_page_pdf_vectors_summary(*IDS, "page-1").segments
        for row, (line, length, direction) in zip(rows, cases, strict=True):
            with self.subTest(line=line):
                self.assertEqual((row.x1, row.y1, row.x2, row.y2), line)
                self.assertAlmostEqual(row.length, length, places=3)
                self.assertEqual(row.orientation, direction)

    def test_text_rows_have_every_side_of_the_box(self):
        row = self.service.get_page_pdf_text_summary(*IDS, "page-1").runs[1]
        self.assert_row(
            row,
            {
                "snippet": "Door schedule",
                "left": 12.0,
                "top": 40.0,
                "right": 80.0,
                "bottom": 50.0,
                "character_count": 13,
                "text": None,
            },
        )

    def test_a_search_returns_a_run_of_up_to_120_characters_whole(self):
        for length, shortened in ((100, False), (120, False), (121, True)):
            text = "door " + "x" * (length - 5)
            self.pdf.get_text_runs = lambda _path, _index, text=text: [
                PdfTextRunDto(text, 0, 0, 1, 1)
            ]
            match = self.service.search_page_pdf_text(*IDS, "page-1", "door").matches[0]
            with self.subTest(length=length):
                self.assertEqual(
                    match.snippet, text[:120] + "..." if shortened else text
                )


class McpAreaAndLayerAnswerTests(McpAnswerCase):
    def setUp(self):
        super().setUp()
        self.data.bid_takeoffs += [
            Takeoff(uid="lost", condition_uid="gone", page_uid="", area_uid="area-1"),
            Takeoff(
                uid="off", condition_uid="cond-2", page_uid="page-3", area_uid="area-1"
            ),
        ]

    def test_area_rows_are_complete(self):
        deck = {
            "uid": "area-1",
            "bid_uid": "bid-1",
            "parent_uid": "",
            "name": "Level One Deck",
            "sequence": 1,
            "guid": "{AREA-1}",
            "child_uids": ["area-2"],
            "takeoff_count": 4,
            "visible_takeoff_count": 3,
            "page_count": 2,
        }
        nested = {
            "uid": "area-2",
            "bid_uid": "bid-1",
            "parent_uid": "area-1",
            "name": "Nested Area",
            "sequence": 2,
            "guid": "{AREA-2}",
            "child_uids": [],
            "takeoff_count": 0,
            "visible_takeoff_count": 0,
            "page_count": 0,
        }
        rows = self.service.list_areas(*IDS)
        self.assertEqual([asdict(row) for row in rows], [deck, nested])
        summary = self.service.get_area_summary(*IDS, "area-1")
        self.assert_part(summary, area=deck, children=[nested])
        self.assertEqual(
            [asdict(page) for page in summary.pages if page.page_uid == "page-1"],
            [
                {
                    "page_uid": "page-1",
                    "page_name": "A101",
                    "takeoff_count": 2,
                    "visible_takeoff_count": 2,
                }
            ],
        )

    def test_the_unassigned_area_counts_only_takeoffs_without_an_area(self):
        unassigned = {
            "uid": "0",
            "bid_uid": "bid-1",
            "parent_uid": "",
            "name": "Unassigned",
            "sequence": 0,
            "guid": "",
            "child_uids": [],
        }
        visible = Takeoff(
            uid="free", condition_uid="cond-1", page_uid="page-1", area_uid=""
        )
        hidden = self.data.bid_takeoffs[2]
        for takeoffs, counts in (([hidden, visible], (2, 1, 2)), ([], (0, 0, 0))):
            with self.subTest(counts=counts):
                self.data.bid_takeoffs = takeoffs
                self.assert_row(
                    self.service.get_area_summary(*IDS, "0").area,
                    {
                        **unassigned,
                        "takeoff_count": counts[0],
                        "visible_takeoff_count": counts[1],
                        "page_count": counts[2],
                    },
                )

    def test_an_area_name_is_resolved_only_for_an_existing_area(self):
        for area_uid, name in (("area-2", "Nested Area"), ("0", None), ("x", None)):
            with self.subTest(area_uid=area_uid):
                self.assertEqual(self.service.resolve_area_name(*IDS, area_uid), name)

    def test_layer_rows_are_complete(self):
        self.data.bid_layers.append(
            BidLayer("layer-3", "bid-1", "Spare", True, 3, is_template=True)
        )
        rows = [asdict(row) for row in self.service.list_layers(*IDS)]
        names = ("uid", "name", "visible", "sequence", "is_template", "is_locked")
        counts = ("condition_count", "takeoff_count", "annotation_count")
        self.assertEqual(
            rows,
            [
                dict(zip(names + counts, values, strict=True))
                for values in (
                    ("layer-1", "Takeoff", True, 1, False, False, 2, 2, 2),
                    ("layer-2", "Hidden", False, 2, False, True, 1, 2, 0),
                    ("layer-3", "Spare", True, 3, True, False, 0, 0, 0),
                )
            ],
        )


class McpCheckAnswerTests(McpAnswerCase):
    def test_takeoffs_without_an_existing_page_are_unplaced(self):
        self.data.bid_takeoffs += [
            Takeoff(uid=uid, condition_uid="cond-1", page_uid=page, position=[1.0, 2.0])
            for uid, page in (("a", ""), ("b", "NO_PAGE_ID"), ("c", "deleted"))
        ]
        self.data.pages["NO_PAGE_ID"] = Page(uid="NO_PAGE_ID", name="Unplaced")
        rows = self.service.find_unplaced_takeoffs(*IDS).takeoffs
        self.assertEqual(
            [(row.uid, row.position) for row in rows],
            [("a", None), ("b", None), ("c", None)],
        )

    def test_conditions_without_a_name_are_no_duplicates(self):
        self.data.bid_conditions = {
            uid: Condition(uid=uid, name=name)
            for uid, name in (
                ("1", ""),
                ("2", "  "),
                ("3", " Wall  A"),
                ("4", "wall a"),
            )
        }
        groups = self.service.find_duplicate_conditions(*IDS).groups
        self.assertEqual(
            [[row.uid for row in group.conditions] for group in groups], [["3", "4"]]
        )

    def test_a_condition_with_one_quantity_is_not_a_zero_quantity_condition(self):
        self.data.bid_takeoffs = [
            Takeoff(
                uid="t",
                condition_uid="c",
                page_uid="page-1",
                position=[0, 0, 120, 0, 120, 120, 0, 120],
            )
        ]
        for calcs, zero in (
            ((CALC_AREA, CALC_VOLUME, CALC_VOLUME), []),
            ((CALC_VOLUME, CALC_AREA, CALC_VOLUME), []),
            ((CALC_VOLUME, CALC_VOLUME, CALC_AREA), []),
            ((CALC_VOLUME, CALC_VOLUME, CALC_VOLUME), ["c"]),
        ):
            with self.subTest(calcs=calcs):
                self.data.bid_conditions = {
                    "c": Condition(
                        "c",
                        condition_type=Condition.TYPE_AREA,
                        calc_type1=calcs[0],
                        calc_type2=calcs[1],
                        calc_type3=calcs[2],
                    )
                }
                rows = self.service.find_zero_quantity_conditions(*IDS).conditions
                self.assertEqual([row.condition.uid for row in rows], zero)

    def test_only_a_child_of_an_area_condition_is_a_hole(self):
        self.data.bid_conditions = {
            "slab": Condition("slab", condition_type=Condition.TYPE_AREA, ref_no=1),
            "bolt": Condition(
                "bolt", condition_type=Condition.TYPE_ATTACHMENT, ref_no=2
            ),
        }
        self.data.bid_takeoffs = [
            Takeoff(
                uid=f"{condition}-1",
                condition_uid=condition,
                page_uid="page-1",
                parent_uid="floor",
            )
            for condition in ("slab", "bolt", "gone")
        ]
        summary = self.service.get_bid_quantity_summary(*IDS)
        self.assertEqual(
            [
                (row.condition.uid, row.takeoff_count, row.hole_count, row.page_count)
                for row in summary.conditions
            ],
            [("slab", 0, 1, 1), ("bolt", 1, 0, 1)],
        )
        self.assertEqual(
            [[asdict(page) for page in row.pages] for row in summary.conditions],
            [
                [
                    {
                        "page_uid": "page-1",
                        "page_name": "A101",
                        "takeoff_count": 1,
                        "visible_takeoff_count": 1,
                    }
                ]
            ]
            * 2,
        )
        self.assertEqual(
            [
                (row.condition_uid, row.takeoff_count, row.hole_count)
                for row in self.service.get_page_quantity_summary(*IDS, "page-1")
            ],
            [("slab", 0, 1), ("bolt", 1, 0)],
        )
        self.assertEqual(
            McpReadService._count_takeoffs(
                self.data.bid_takeoffs, self.data.bid_conditions
            ),
            (2, 1),
        )
