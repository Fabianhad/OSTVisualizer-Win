import importlib
import os
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from ost_visualizer.application.dtos.export_dto import (
    ExportErrorCode,
    ExportProgressCallback,
    ExportResultDto,
)
from ost_visualizer.domain.dtos.raw_bid_data_dto import RawBidData
from ost_visualizer.presentation.visualization.exporters import osp_exporter
from ost_visualizer.presentation.visualization.exporters.osp_exporter import OspExporter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import hashlib
import re
from dataclasses import FrozenInstanceError

from ost_visualizer.infrastructure.mdb.xml_documents import (
    parse_xml_file,
    parse_xml_text,
)
from ost_visualizer.presentation.texts import (
    OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING,
    OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING_AND_MORE,
)
from ost_visualizer.presentation.visualization.exporters import (
    osp_exporter as osp_exporter_module,
)
from ost_visualizer.shared.texts import (
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
    FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED,
)
from tests.helpers.denied_folder import no_new_files


class OspExporterProgressTests(unittest.TestCase):
    def _unused_ost_exporter_factory(self, _uom_service):
        self.fail("OST exporter should not be constructed")

    def _make_osp_exporter(self, ost_exporter_factory=None):
        return OspExporter(
            SimpleNamespace(),
            "1.0",
            ost_exporter_factory or self._unused_ost_exporter_factory,
        )

    def test_collect_images_reports_each_included_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "first.pdf"
            second = Path(tmp) / "second.tif"
            ignored = Path(tmp) / "ignored.jpg"
            first.write_bytes(b"pdf")
            second.write_bytes(b"tif")
            ignored.write_bytes(b"jpg")
            raw_data = RawBidData(
                bid_tables={
                    "BidPages": [
                        {"ImagePath": str(first), "OverlayImagePath": ""},
                        {"ImagePath": str(ignored), "OverlayImagePath": str(second)},
                        {"ImagePath": str(first), "OverlayImagePath": ""},
                    ]
                }
            )
            exporter = self._make_osp_exporter()
            (
                _package_data,
                image_sources,
                missing,
            ) = exporter._prepare_package_data(raw_data)
            self.assertEqual(missing, [])
            source_files = []
            archive_names = []
            progress = []
            exporter._collect_images(
                image_sources,
                source_files,
                archive_names,
                lambda current, total, description: progress.append(
                    (current, total, description)
                ),
            )
        self.assertEqual(source_files, [str(first.resolve()), str(second.resolve())])
        self.assertEqual(
            archive_names,
            ["TempImages!.tmp\\first.pdf", "TempImages!.tmp\\second.tif"],
        )
        self.assertEqual(
            progress,
            [(1, 2, "Collecting first.pdf"), (2, 2, "Collecting second.tif")],
        )

    def test_collect_images_without_images_reports_nothing_and_appends_nothing(self):
        source_files = ["existing.ost"]
        archive_names = ["Bid.ost"]
        progress = []
        self._make_osp_exporter()._collect_images(
            {},
            source_files,
            archive_names,
            lambda current, total, description: progress.append(
                (current, total, description)
            ),
        )
        self.assertEqual(source_files, ["existing.ost"])
        self.assertEqual(archive_names, ["Bid.ost"])
        self.assertEqual(progress, [])

    def test_prepare_package_data_flattens_distinct_same_filename_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            first_dir = Path(tmp) / "first"
            second_dir = Path(tmp) / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = first_dir / "sheet.pdf"
            second = second_dir / "sheet.pdf"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            raw_data = RawBidData(
                bid_row={"UID": "1", "JobName": "Bid"},
                bid_tables={
                    "BidPages": [
                        {"UID": "10", "BidUID": "1", "ImagePath": str(first)},
                        {"UID": "11", "BidUID": "1", "ImagePath": str(second)},
                    ]
                },
            )
            exporter = self._make_osp_exporter()
            (
                package_data,
                image_sources,
                missing,
            ) = exporter._prepare_package_data(raw_data)
        page_paths = [row["ImagePath"] for row in package_data.bid_tables["BidPages"]]
        self.assertEqual(missing, [])
        self.assertEqual(len(image_sources), 2)
        self.assertEqual(
            set(image_sources.values()), {str(first.resolve()), str(second.resolve())}
        )
        self.assertEqual(len({path.casefold() for path in image_sources}), 2)
        self.assertTrue(
            all(
                path.startswith("TempImages!.tmp\\") and path.count("\\") == 1
                for path in image_sources
            )
        )
        self.assertEqual(len(set(page_paths)), 2)
        self.assertEqual(set(page_paths), set(image_sources))
        # Each Page row must point at the member holding its own drawing file.
        self.assertTrue(page_paths[0].startswith("TempImages!.tmp\\10_"))
        self.assertTrue(page_paths[1].startswith("TempImages!.tmp\\11_"))
        self.assertTrue(all(path.endswith("_sheet.pdf") for path in page_paths))
        self.assertEqual(image_sources[page_paths[0]], str(first.resolve()))
        self.assertEqual(image_sources[page_paths[1]], str(second.resolve()))
        # The caller's rows keep the original database paths.
        self.assertEqual(
            [row["ImagePath"] for row in raw_data.bid_tables["BidPages"]],
            [str(first), str(second)],
        )

    def test_prepare_package_data_preserves_database_paths_for_unique_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "A0.01.pdf"
            image.write_bytes(b"pdf")
            raw_data = RawBidData(
                bid_row={"UID": "1", "JobName": "Ignored"},
                bid_tables={
                    "BidPages": [{"UID": "10", "BidUID": "1", "ImagePath": str(image)}]
                },
            )
            exporter = self._make_osp_exporter()
            (
                package_data,
                image_sources,
                missing,
            ) = exporter._prepare_package_data(raw_data)
        self.assertEqual(missing, [])
        self.assertEqual(
            image_sources, {"TempImages!.tmp\\A0.01.pdf": str(image.resolve())}
        )
        self.assertEqual(
            package_data.bid_tables["BidPages"][0]["ImagePath"],
            str(image),
        )
        self.assertFalse(
            package_data.bid_tables["BidPages"][0]["ImagePath"].startswith(
                "TempImages!.tmp"
            )
        )

    def test_a_drawing_whose_name_must_change_is_found_under_its_new_name(self):
        for name, member in (
            ("NUL.pdf", "TempImages!.tmp\\NUL_.pdf"),
            ("con.v2.tif", "TempImages!.tmp\\con_.v2.tif"),
            (" plan.pdf", "TempImages!.tmp\\plan.pdf"),
        ):
            with self.subTest(name=name):
                source = str(Path("drawings") / name)
                raw_data = RawBidData(
                    bid_row={"UID": "1"},
                    bid_tables={"BidPages": [{"UID": "10", "ImagePath": source}]},
                )
                with (
                    patch.object(Path, "exists", return_value=True),
                    patch.object(Path, "resolve", lambda path: path),
                ):
                    package_data, image_sources, missing = (
                        self._make_osp_exporter()._prepare_package_data(raw_data)
                    )
                self.assertEqual(missing, [])
                self.assertEqual(image_sources, {member: source})
                self.assertEqual(
                    package_data.bid_tables["BidPages"][0]["ImagePath"], member
                )

    def test_prepare_package_data_maps_case_insensitive_filename_collisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            first_dir = Path(tmp) / "first"
            second_dir = Path(tmp) / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = first_dir / "sheet.pdf"
            second = second_dir / "SHEET.PDF"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            raw_data = RawBidData(
                bid_row={"UID": "1", "JobName": "Bid"},
                bid_tables={
                    "BidPages": [
                        {"UID": "10", "BidUID": "1", "ImagePath": str(first)},
                        {"UID": "11", "BidUID": "1", "ImagePath": str(second)},
                    ]
                },
            )
            exporter = self._make_osp_exporter()
            (
                package_data,
                image_sources,
                missing,
            ) = exporter._prepare_package_data(raw_data)
        page_paths = [row["ImagePath"] for row in package_data.bid_tables["BidPages"]]
        self.assertEqual(missing, [])
        self.assertEqual(len(image_sources), 2)
        self.assertEqual(
            set(image_sources.values()), {str(first.resolve()), str(second.resolve())}
        )
        self.assertEqual(len({path.casefold() for path in image_sources}), 2)
        self.assertTrue(all(path.count("\\") == 1 for path in image_sources))
        self.assertEqual(len(set(page_paths)), 2)
        self.assertEqual(set(page_paths), set(image_sources))
        self.assertEqual(image_sources[page_paths[0]], str(first.resolve()))
        self.assertEqual(image_sources[page_paths[1]], str(second.resolve()))
        self.assertTrue(page_paths[0].endswith("_sheet.pdf"))
        self.assertTrue(page_paths[1].endswith("_SHEET.PDF"))

    def test_prepare_package_data_avoids_generated_and_direct_name_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first" / "sheet.pdf"
            second = root / "second" / "sheet.pdf"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            exporter = self._make_osp_exporter()
            generated_member = exporter._collision_package_image_member_path(
                str(first.resolve()).casefold(),
                first.name,
                "10",
            )
            third = root / "third" / PureWindowsPath(generated_member).name
            third.parent.mkdir()
            third.write_bytes(b"third")
            raw_data = RawBidData(
                bid_tables={
                    "BidPages": [
                        {"UID": "10", "ImagePath": str(first)},
                        {"UID": "11", "ImagePath": str(second)},
                        {"UID": "12", "ImagePath": str(third)},
                    ]
                }
            )
            package_data, image_sources, missing = exporter._prepare_package_data(
                raw_data
            )
            repeated_data, repeated_sources, repeated_missing = (
                exporter._prepare_package_data(raw_data)
            )
        page_paths = [row["ImagePath"] for row in package_data.bid_tables["BidPages"]]
        self.assertEqual(missing, [])
        self.assertEqual(len(image_sources), 3)
        self.assertEqual(len({name.casefold() for name in image_sources}), 3)
        self.assertEqual(
            set(image_sources.values()),
            {str(first.resolve()), str(second.resolve()), str(third.resolve())},
        )
        self.assertEqual(set(page_paths), set(image_sources))
        self.assertTrue(all(name.count("\\") == 1 for name in image_sources))
        # The generated member name for the first image wins; the third image whose
        # own file name equals it is renamed with a numeric suffix.
        self.assertEqual(page_paths[0], generated_member)
        self.assertEqual(
            page_paths[2],
            generated_member[: -len(".pdf")] + "_2.pdf",
        )
        self.assertEqual(image_sources[page_paths[0]], str(first.resolve()))
        self.assertEqual(image_sources[page_paths[1]], str(second.resolve()))
        self.assertEqual(image_sources[page_paths[2]], str(third.resolve()))
        self.assertEqual(repeated_missing, missing)
        self.assertEqual(repeated_sources, image_sources)
        self.assertEqual(
            [row["ImagePath"] for row in repeated_data.bid_tables["BidPages"]],
            page_paths,
        )

    def test_osp_export_writes_original_app_compatible_flat_image_member(self):
        class FakeOstExporter:
            def __init__(self, _uom_service):
                pass

            def export(self, _raw_data, output_path, on_progress=None):
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "sheet.pdf"
            image.write_bytes(b"pdf")
            output = Path(tmp) / "out.osp"
            raw_data = RawBidData(
                bid_tables={"BidPages": [{"UID": "10", "ImagePath": str(image)}]}
            )
            exporter = self._make_osp_exporter(FakeOstExporter)
            result = exporter.export(raw_data, str(output))
            archive_names = list(osp_exporter.ost_cab.list_cab(str(output)))
        self.assertTrue(result.success, result.error_message)
        self.assertEqual(
            archive_names, ["Bid.ost", "BidTrans.xml", "TempImages!.tmp\\sheet.pdf"]
        )
        self.assertFalse(
            any(
                name.startswith("TempImages!.tmp\\") and name.count("\\") > 1
                for name in archive_names
            )
        )

    def test_prepare_package_data_reports_missing_drawing_files(self):
        raw_data = RawBidData(
            bid_row={"UID": "1", "JobName": "Bid"},
            bid_tables={
                "BidPages": [
                    {
                        "UID": "10",
                        "BidUID": "1",
                        "ImagePath": r"C:\missing\sheet.pdf",
                    }
                ]
            },
        )
        exporter = self._make_osp_exporter()
        (
            package_data,
            image_sources,
            missing,
        ) = exporter._prepare_package_data(raw_data)
        self.assertEqual(image_sources, {})
        self.assertEqual(missing, [r"C:\missing\sheet.pdf"])
        self.assertEqual(
            package_data.bid_tables["BidPages"][0]["ImagePath"],
            r"C:\missing\sheet.pdf",
        )

    def test_the_missing_drawing_list_shows_ten_files_and_counts_the_rest(self):
        for count, more_count in ((10, 0), (11, 1), (13, 3)):
            with self.subTest(count=count):
                raw_data = RawBidData(
                    bid_tables={
                        "BidPages": [
                            {
                                "UID": str(index),
                                "ImagePath": rf"C:\missing\s{index}.pdf",
                            }
                            for index in range(count)
                        ]
                    }
                )
                result = self._make_osp_exporter().export(raw_data, "unused.osp")
                shown = "; ".join(rf"C:\missing\s{index}.pdf" for index in range(10))
                self.assertEqual(
                    result.error_message,
                    (
                        OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING_AND_MORE.format(
                            preview=shown, more_count=more_count
                        )
                        if more_count
                        else OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING.format(
                            preview=shown
                        )
                    ),
                )
                self.assertNotIn("+", result.error_message)

    def test_member_names_that_collide_get_numbered_from_two_without_case_sensitivity(
        self,
    ):
        exporter = self._make_osp_exporter()
        reserved = set()
        reserve = exporter._reserve_package_image_member_path
        preferred = "TempImages!.tmp\\Plan.pdf"
        self.assertEqual(reserve(preferred, reserved), preferred)
        self.assertEqual(reserve(preferred, reserved), "TempImages!.tmp\\Plan_2.pdf")
        self.assertEqual(
            reserve("TempImages!.tmp\\PLAN.PDF", reserved),
            "TempImages!.tmp\\PLAN_3.PDF",
        )
        self.assertEqual(
            reserved,
            {
                "tempimages!.tmp\\plan.pdf",
                "tempimages!.tmp\\plan_2.pdf",
                "tempimages!.tmp\\plan_3.pdf",
            },
        )

    def test_colliding_images_are_named_by_page_and_a_sixteen_character_digest(self):

        exporter = self._make_osp_exporter()
        member = exporter._collision_package_image_member_path(
            "c:\\a\\plan.pdf", "plan.pdf", "p-1"
        )
        digest = hashlib.sha1(b"c:\\a\\plan.pdf", usedforsecurity=False).hexdigest()[
            :16
        ]
        self.assertEqual(member, f"TempImages!.tmp\\p_1_{digest}_plan.pdf")
        key_digest = hashlib.sha1(b"k", usedforsecurity=False).hexdigest()[:16]
        self.assertEqual(
            exporter._collision_package_image_member_path("k", "x.pdf", ""),
            f"TempImages!.tmp\\page_{key_digest}_x.pdf",
        )

    def test_image_file_names_lose_path_characters_and_default_to_image(self):
        exporter = self._make_osp_exporter()
        self.assertEqual(
            exporter._package_image_member_path('a/b\\c:d*e?f"g<h>i|j.pdf'),
            "TempImages!.tmp\\a_b_c_d_e_f_g_h_i_j.pdf",
        )
        for blank in ("", "   "):
            self.assertEqual(
                exporter._package_image_member_path(blank), "TempImages!.tmp\\image"
            )
        self.assertEqual(
            exporter._safe_path_component("   ", default="fallback"), "fallback"
        )
        self.assertEqual(
            exporter._safe_path_component("  name  ", default="fallback"), "name"
        )

    def test_the_transfer_file_carries_the_version_a_fresh_guid_and_the_send_date(self):
        datetime = importlib.import_module("datetime").datetime

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 3, 4, 15, 7)

        exporter = OspExporter(
            SimpleNamespace(), "9.8.7", self._unused_ost_exporter_factory
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(osp_exporter, "datetime", FixedDatetime):
                path = exporter._generate_bid_trans_xml(Path(tmp))
            self.assertEqual(path, Path(tmp) / "BidTrans.xml")
            text = path.read_text(encoding="utf-8")
        root = parse_xml_text(text)
        self.assertEqual(root.tag, "XML_ROOT")
        dpc = root.find("DPC")
        self.assertEqual(dpc.get("Version"), "9.8.7")
        self.assertEqual(dpc.get("SendDate"), "03/04/2026 03:07 PM")
        self.assertRegex(
            dpc.get("STSGUID"), r"\A\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}\Z"
        )
        self.assertEqual(text.count("\n"), 2)
        self.assertTrue(re.fullmatch(r"<XML_ROOT>\n<DPC [^>]*/>\n</XML_ROOT>", text))

    def test_every_transfer_file_gets_its_own_guid(self):

        exporter = self._make_osp_exporter()
        guids = set()
        with tempfile.TemporaryDirectory() as tmp:
            for _ in range(3):
                path = exporter._generate_bid_trans_xml(Path(tmp))
                guids.add(parse_xml_file(path).getroot().find("DPC").get("STSGUID"))
        self.assertEqual(len(guids), 3)

    def test_package_image_references_are_immutable(self):

        reference = osp_exporter._PackageImageReference(
            {}, "ImagePath", "c", "s", "f", "1"
        )
        with self.assertRaises(FrozenInstanceError):
            reference.filename = "other"

    def test_the_embedded_ost_gets_every_row_of_the_bid(self):
        raw_data = RawBidData(
            bid_row={"UID": "1", "JobName": "Bid"},
            bid_tables={
                "BidPages": [{"UID": "10", "BidUID": "1"}],
                "Conditions": [{"UID": "20"}, {"UID": "21"}],
            },
            page_tables={
                "Takeoffs": [{"UID": "30"}, {"UID": "31"}],
                "Annotations": [{"UID": "40"}],
            },
            global_tables={"Employees": [{"UID": "50"}], "UOM": [{"UID": "60"}]},
        )
        received = []

        class RecordingOstExporter:
            def __init__(self, _uom_service):
                pass

            def export(self, package_data, output_path, on_progress=None):
                received.append(package_data)
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            result = self._make_osp_exporter(RecordingOstExporter).export(
                raw_data, str(Path(tmp) / "out.osp")
            )
        self.assertTrue(result.success, result.error_message)
        self.assertEqual(received, [raw_data])

    def test_a_page_without_both_its_drawings_lists_both(self):
        paths = [str(Path("missing") / name) for name in ("base.pdf", "overlay.tif")]
        raw_data = RawBidData(
            bid_tables={
                "BidPages": [
                    {
                        "UID": "10",
                        "ImagePath": paths[0],
                        "OverlayImagePath": paths[1],
                    }
                ]
            }
        )
        _package_data, _sources, missing = (
            self._make_osp_exporter()._prepare_package_data(raw_data)
        )
        self.assertEqual(missing, paths)

    def test_osp_export_with_missing_drawing_files_fails_before_building_ost(self):
        raw_data = RawBidData(
            bid_tables={
                "BidPages": [
                    {"UID": "10", "ImagePath": r"C:\missing\sheet.pdf"},
                    {"UID": "11", "OverlayImagePath": r"C:\missing\overlay.tif"},
                ]
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.osp"
            with patch.object(osp_exporter.ost_cab, "create_cab_with_names") as cab:
                result = self._make_osp_exporter().export(raw_data, str(output))
            self.assertFalse(output.exists())
            self.assertEqual(os.listdir(tmp), [])
        self.assertFalse(result.success)
        self.assertEqual(result.format_name, "OSP")
        self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
        self.assertEqual(
            result.error_message,
            "Cannot export OSP because referenced drawing files are missing: "
            r"C:\missing\sheet.pdf; C:\missing\overlay.tif",
        )
        cab.assert_not_called()

    def test_osp_export_reports_image_progress_before_packaging(self):
        class FakeOstExporter:
            def __init__(self, _uom_service):
                pass

            def export(
                self,
                _raw_data,
                output_path,
                on_progress: ExportProgressCallback | None = None,
            ):
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "sheet.pdf"
            output = Path(tmp) / "out.osp"
            image.write_bytes(b"pdf")
            raw_data = RawBidData(
                bid_tables={
                    "BidPages": [{"ImagePath": str(image), "OverlayImagePath": ""}]
                }
            )
            cab_calls = []
            progress = []
            original_create_cab = osp_exporter.ost_cab.create_cab_with_names
            try:
                osp_exporter.ost_cab.create_cab_with_names = (
                    lambda source_files, archive_names, output_file: (
                        cab_calls.append(
                            (list(source_files), list(archive_names), output_file)
                        )
                        or True
                    )
                )

                def call_FakeOstExporter(uom_service):
                    return FakeOstExporter(uom_service)

                exporter = self._make_osp_exporter(call_FakeOstExporter)
                result = exporter.export(
                    raw_data,
                    str(output),
                    "Bid",
                    on_progress=lambda current, total, description: progress.append(
                        (current, total, description)
                    ),
                )
            finally:
                osp_exporter.ost_cab.create_cab_with_names = original_create_cab
        self.assertTrue(result.success)
        self.assertEqual(
            progress,
            [
                (1, 4, "Building OST"),
                (2, 4, "Writing metadata"),
                (3, 4, "Collecting images"),
                (1, 1, "Collecting sheet.pdf"),
                (4, 4, "Packaging archive"),
            ],
        )
        self.assertEqual(len(cab_calls), 1)
        self.assertEqual(
            cab_calls[0][1], ["Bid.ost", "BidTrans.xml", "TempImages!.tmp\\sheet.pdf"]
        )
        self.assertEqual(cab_calls[0][0][2], str(image.resolve()))

    def test_osp_export_preserves_database_image_paths_in_embedded_ost(self):
        class FakeOstExporter:
            captured_rows: ClassVar[list] = []

            def __init__(self, _uom_service):
                pass

            def export(
                self,
                raw_data,
                output_path,
                on_progress: ExportProgressCallback | None = None,
            ):
                self.captured_rows = [
                    dict(row) for row in raw_data.bid_tables.get("BidPages", [])
                ]
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "A0.02.pdf"
            output = Path(tmp) / "out.osp"
            image.write_bytes(b"pdf")
            raw_data = RawBidData(
                bid_tables={
                    "BidPages": [{"ImagePath": str(image), "OverlayImagePath": ""}]
                }
            )
            archive_name_calls = []
            original_create_cab = osp_exporter.ost_cab.create_cab_with_names
            try:
                osp_exporter.ost_cab.create_cab_with_names = (
                    lambda _source_files, archive_names, _output_file: (
                        archive_name_calls.append(list(archive_names)) or True
                    )
                )
                fake_exporter = FakeOstExporter(SimpleNamespace())
                exporter = self._make_osp_exporter(
                    lambda _uom_service: fake_exporter,
                )
                result = exporter.export(
                    raw_data,
                    str(output),
                    "26-053 8201 Metcalf Overland Park, KS",
                )
            finally:
                osp_exporter.ost_cab.create_cab_with_names = original_create_cab
        self.assertTrue(result.success)
        self.assertEqual(
            fake_exporter.captured_rows,
            [{"ImagePath": str(image), "OverlayImagePath": ""}],
        )
        self.assertEqual(
            archive_name_calls,
            [
                [
                    "26-053 8201 Metcalf Overland Park, KS.ost",
                    "BidTrans.xml",
                    "TempImages!.tmp\\A0.02.pdf",
                ]
            ],
        )

    def test_osp_export_failure_preserves_existing_destination(self):
        class FakeOstExporter:
            def export(self, _raw_data, output_path):
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "existing.osp"
            output.write_bytes(b"existing archive")
            cab_outputs = []

            def fail_after_partial_write(_source_files, _archive_names, temp_output):
                cab_outputs.append(Path(temp_output))
                Path(temp_output).write_bytes(b"partial archive")
                return False

            with patch.object(
                osp_exporter.ost_cab,
                "create_cab_with_names",
                side_effect=fail_after_partial_write,
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: FakeOstExporter()
                ).export(RawBidData(), str(output))
            self.assertFalse(result.success)
            self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
            self.assertEqual(result.format_name, "OSP")
            self.assertEqual(
                result.error_message,
                EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
            )
            self.assertNotIn("CAB", result.error_message)
            self.assertEqual(output.read_bytes(), b"existing archive")
            self.assertEqual(len(cab_outputs), 1)
            self.assertNotEqual(cab_outputs[0], output)
            self.assertFalse(cab_outputs[0].exists())
            self.assertEqual(os.listdir(tmp), ["existing.osp"])

    def test_osp_export_success_replaces_existing_destination_without_leftovers(self):
        class FakeOstExporter:
            def export(self, _raw_data, output_path):
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "existing.osp"
            output.write_bytes(b"existing archive")
            cab_outputs = []

            def write_new_archive(_source_files, _archive_names, temp_output):
                cab_outputs.append(Path(temp_output))
                Path(temp_output).write_bytes(b"new archive")
                return True

            with patch.object(
                osp_exporter.ost_cab,
                "create_cab_with_names",
                side_effect=write_new_archive,
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: FakeOstExporter()
                ).export(RawBidData(), str(output))
            self.assertTrue(result.success, result.error_message)
            self.assertEqual(output.read_bytes(), b"new archive")
            self.assertEqual(len(cab_outputs), 1)
            self.assertNotEqual(cab_outputs[0], output)
            self.assertEqual(os.listdir(tmp), ["existing.osp"])

    class _OkOstExporter:
        def export(self, _raw_data, output_path):
            Path(output_path).write_text("ost", encoding="utf-8")
            return ExportResultDto(success=True, format_name="OST")

    def _export_capturing_cab(self, output, bid_name="Bid", raw_data=None):
        calls = []

        def record(source_files, archive_names, temp_output):
            calls.append((list(source_files), list(archive_names), temp_output))
            Path(temp_output).write_bytes(b"archive")
            return True

        with patch.object(
            osp_exporter.ost_cab, "create_cab_with_names", side_effect=record
        ):
            result = self._make_osp_exporter(
                lambda _uom_service: self._OkOstExporter()
            ).export(raw_data or RawBidData(), str(output), bid_name)
        return result, calls

    def test_the_embedded_ost_is_named_after_a_sanitized_bid_name(self):
        for bid_name, expected in (
            ("", "Bid.ost"),
            ("   ", "Bid.ost"),
            ("xyz", "xyz.ost"),
            ('a/b\\c:d*e?f"g<h>i|j', "a_b_c_d_e_f_g_h_i_j.ost"),
            ("  Plan A  ", "Plan A.ost"),
            ("NUL", "NUL_.ost"),
            (" con ", "con_.ost"),
            ("COM1.v2", "COM1_.v2.ost"),
            ("Console", "Console.ost"),
        ):
            with self.subTest(bid_name=bid_name):
                with tempfile.TemporaryDirectory() as tmp:
                    result, calls = self._export_capturing_cab(
                        Path(tmp) / "out.osp", bid_name
                    )
                self.assertTrue(result.success, result.error_message)
                self.assertEqual(calls[0][1][0], expected)

    def test_the_archive_is_built_in_a_hidden_temp_file_beside_the_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.osp"
            result, calls = self._export_capturing_cab(output)
            self.assertTrue(result.success, result.error_message)
            temp_output = Path(calls[0][2])
            self.assertEqual(temp_output.parent, output.resolve().parent)
            self.assertRegex(temp_output.name, r"^\.osp-\w{8}\.tmp$")
            self.assertEqual(output.read_bytes(), b"archive")
            self.assertEqual(os.listdir(tmp), ["out.osp"])
        self.assertEqual((result.format_name, result.error_message), ("OSP", None))

    def test_failures_are_logged_with_their_cause(self):
        class RaisingOstExporter:
            error: ClassVar[Exception]

            def export(self, _raw_data, _output_path):
                raise self.error

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "bid.osp"
            with (
                patch.object(
                    osp_exporter.ost_cab, "create_cab_with_names", return_value=False
                ),
                self.assertLogs(osp_exporter.logger, "ERROR") as logs,
            ):
                self._make_osp_exporter(lambda _uom: self._OkOstExporter()).export(
                    RawBidData(), str(output)
                )
            self.assertEqual(
                [record.getMessage() for record in logs.records],
                [f"CAB archive creation failed for {output.resolve()}"],
            )
            for error in (OSError("disk unplugged"), ValueError("bad data")):
                RaisingOstExporter.error = error
                with (
                    self.subTest(error=error),
                    self.assertLogs(osp_exporter.logger, "ERROR") as logs,
                ):
                    self._make_osp_exporter(lambda _uom: RaisingOstExporter()).export(
                        RawBidData(), str(output)
                    )
                    self.assertEqual(len(logs.records), 1)
                    self.assertIs(logs.records[0].exc_info[1], error)

    def test_a_finished_export_has_no_temporary_file_to_remove(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                osp_exporter.ost_cab, "create_cab_with_names", return_value=True
            ),
            patch.object(osp_exporter.os, "remove") as remove,
        ):
            result = self._make_osp_exporter(lambda _uom: self._OkOstExporter()).export(
                RawBidData(), str(Path(tmp) / "bid.osp")
            )
        self.assertTrue(result.success)
        remove.assert_not_called()

    def test_the_messages_of_the_embedded_ost_are_passed_on(self):
        class TellingOstExporter:
            def export(self, _raw_data, output_path):
                Path(output_path).write_text("ost", encoding="utf-8")
                return ExportResultDto(
                    success=True, format_name="OST", warnings=("first", "second")
                )

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                osp_exporter.ost_cab, "create_cab_with_names", return_value=True
            ),
        ):
            result = self._make_osp_exporter(
                lambda _uom_service: TellingOstExporter()
            ).export(RawBidData(), str(Path(tmp) / "out.osp"))
        self.assertTrue(result.success, result.error_message)
        self.assertEqual(result.warnings, ("first", "second"))

    def test_a_failing_ost_exporter_aborts_the_export_with_its_message(self):
        for message, expected in (
            ("disk full", "disk full"),
            (None, EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT),
            ("", EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT),
        ):
            with self.subTest(message=message):

                class FailingOstExporter:
                    def export(self, _raw_data, _output_path, message=message):
                        return ExportResultDto(
                            success=False, format_name="OST", error_message=message
                        )

                with tempfile.TemporaryDirectory() as tmp:
                    output = Path(tmp) / "out.osp"
                    with patch.object(
                        osp_exporter.ost_cab, "create_cab_with_names"
                    ) as cab:
                        result = self._make_osp_exporter(
                            lambda _uom_service: FailingOstExporter()
                        ).export(RawBidData(), str(output))
                    self.assertEqual(os.listdir(tmp), [])
                cab.assert_not_called()
                self.assertFalse(result.success)
                self.assertEqual(result.format_name, "OSP")
                self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
                self.assertEqual(result.error_message, expected)

    def test_a_failed_archive_write_is_reported_and_leaves_no_files_behind(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "existing.osp"
            output.write_bytes(b"existing archive")
            with (
                patch.object(
                    osp_exporter.ost_cab,
                    "create_cab_with_names",
                    side_effect=OSError("cab exploded"),
                ),
                self.assertLogs(osp_exporter.logger.name, "ERROR"),
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: self._OkOstExporter()
                ).export(RawBidData(), str(output))
            self.assertEqual(output.read_bytes(), b"existing archive")
            self.assertEqual(os.listdir(tmp), ["existing.osp"])
        self.assertFalse(result.success)
        self.assertEqual(result.format_name, "OSP")
        self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
        self.assertEqual(
            result.error_message,
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
        )

    def test_a_denied_archive_write_names_the_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.osp"
            with (
                patch.object(
                    osp_exporter.ost_cab,
                    "create_cab_with_names",
                    side_effect=PermissionError(13, "denied"),
                ),
                self.assertLogs(osp_exporter.logger.name, "ERROR"),
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: self._OkOstExporter()
                ).export(RawBidData(), str(output))
            self.assertEqual(os.listdir(tmp), [])
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
        self.assertEqual(
            result.error_message,
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON.format(
                reason=FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
            ),
        )

    def test_a_folder_that_takes_no_new_files_is_refused_and_the_old_file_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.osp"
            output.write_bytes(b"existing archive")
            with (
                no_new_files(self, tmp),
                self.assertLogs(osp_exporter.logger.name, "ERROR"),
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: self._OkOstExporter()
                ).export(RawBidData(), str(output))
            self.assertEqual(output.read_bytes(), b"existing archive")
            self.assertEqual(os.listdir(tmp), ["out.osp"])
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
        self.assertEqual(
            result.error_message,
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON.format(
                reason=FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
            ),
        )

    def test_a_non_file_error_is_reported_as_unexpected_without_its_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.osp"
            with (
                patch.object(
                    osp_exporter.ost_cab,
                    "create_cab_with_names",
                    side_effect=ValueError("cab exploded"),
                ),
                self.assertLogs(osp_exporter.logger.name, "ERROR") as logs,
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: self._OkOstExporter()
                ).export(RawBidData(), str(output))
            self.assertEqual(os.listdir(tmp), [])
        self.assertFalse(result.success)
        self.assertEqual(result.format_name, "OSP")
        self.assertEqual(result.error_code, ExportErrorCode.UNEXPECTED)
        self.assertEqual(
            result.error_message,
            EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
        )
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["OSP export failed: cab exploded"],
        )

    def test_a_failed_export_cleans_up_when_the_temp_archive_is_already_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.osp"

            def vanish(_source_files, _archive_names, temp_output):
                os.remove(temp_output)
                return False

            with patch.object(
                osp_exporter.ost_cab, "create_cab_with_names", side_effect=vanish
            ):
                result = self._make_osp_exporter(
                    lambda _uom_service: self._OkOstExporter()
                ).export(RawBidData(), str(output))
            self.assertEqual(os.listdir(tmp), [])
        self.assertEqual(
            result.error_message, EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN
        )
        self.assertEqual(result.format_name, "OSP")

    def test_files_that_are_not_drawings_are_never_reported_missing(self):
        raw_data = RawBidData(
            bid_tables={
                "BidPages": [
                    {"UID": "1", "ImagePath": r"C:\missing\photo.jpg"},
                    {"UID": "2", "OverlayImagePath": r"C:\missing\notes.txt"},
                    {"UID": "3", "ImagePath": r"C:\missing\noextension"},
                ]
            }
        )
        package, sources, missing = self._make_osp_exporter()._prepare_package_data(
            raw_data
        )
        self.assertEqual((sources, missing), ({}, []))
        self.assertEqual(
            [dict(row) for row in package.bid_tables["BidPages"]],
            [dict(row) for row in raw_data.bid_tables["BidPages"]],
        )

    def test_colliding_drawings_on_pages_without_a_uid_are_named_by_page(self):

        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a" / "sheet.pdf"
            second = Path(tmp) / "b" / "sheet.pdf"
            for path in (first, second):
                path.parent.mkdir()
                path.write_bytes(b"pdf")
            raw_data = RawBidData(
                bid_tables={
                    "BidPages": [
                        {"ImagePath": str(first)},
                        {"UID": "", "ImagePath": str(second)},
                    ]
                }
            )
            _package, sources, missing = (
                self._make_osp_exporter()._prepare_package_data(raw_data)
            )
            expected = {
                f"TempImages!.tmp\\page_"
                f"{hashlib.sha1(str(path.resolve()).casefold().encode(), usedforsecurity=False).hexdigest()[:16]}"
                f"_sheet.pdf": str(path.resolve())
                for path in (first, second)
            }
        self.assertEqual((sources, missing), (expected, []))


class PresentationImportExportWorkflowTests(unittest.TestCase):
    def test_osp_export_keeps_named_view_hotlink_tables_and_distinct_same_filename_images(
        self,
    ):
        class CapturingOstExporter:
            captured_raw_data = None

            def __init__(self, _uom_service):
                pass

            def export(
                self,
                raw_data,
                output_path,
                on_progress: ExportProgressCallback | None = None,
            ):
                CapturingOstExporter.captured_raw_data = raw_data
                Path(output_path).write_text("<XML_ROOT />", encoding="utf-8")
                return ExportResultDto(success=True, format_name="OST")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            first_dir = tmp_path / "first"
            second_dir = tmp_path / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = first_dir / "sheet.pdf"
            second = second_dir / "sheet.pdf"
            first.write_bytes(b"%PDF-1.4 first")
            second.write_bytes(b"%PDF-1.4 second")
            raw_data = RawBidData(
                bid_row={"UID": "1", "JobName": "Corpus Workflow"},
                bid_tables={
                    "BidPages": [
                        {"UID": "10", "BidUID": "1", "ImagePath": str(first)},
                        {"UID": "11", "BidUID": "1", "ImagePath": str(second)},
                    ],
                    "BidNamedViews": [
                        {
                            "UID": "201",
                            "BidUID": "1",
                            "BidPageUID": "10",
                            "Name": "View A",
                        }
                    ],
                    "BidHotLinks": [
                        {"UID": "301", "BidUID": "1", "BidPageViewUID": "201"}
                    ],
                },
            )
            cab_calls = []
            original_create_cab = osp_exporter_module.ost_cab.create_cab_with_names
            try:
                osp_exporter_module.ost_cab.create_cab_with_names = (
                    lambda source_files, archive_names, output_file: (
                        cab_calls.append(
                            (list(source_files), list(archive_names), output_file)
                        )
                        or True
                    )
                )

                def call_CapturingOstExporter(uom_service):
                    return CapturingOstExporter(uom_service)

                exporter = OspExporter(
                    SimpleNamespace(),
                    "1.0",
                    call_CapturingOstExporter,
                )
                result = exporter.export(raw_data, str(tmp_path / "out.osp"), "Bid")
            finally:
                osp_exporter_module.ost_cab.create_cab_with_names = original_create_cab
        self.assertTrue(result.success)
        captured = CapturingOstExporter.captured_raw_data
        self.assertIsNotNone(captured)
        page_paths = [row["ImagePath"] for row in captured.bid_tables["BidPages"]]
        self.assertEqual(len(set(page_paths)), 2)
        self.assertTrue(
            all(
                path.startswith("TempImages!.tmp\\") and path.count("\\") == 1
                for path in page_paths
            )
        )
        self.assertEqual(
            captured.bid_tables["BidNamedViews"],
            [{"UID": "201", "BidUID": "1", "BidPageUID": "10", "Name": "View A"}],
        )
        self.assertEqual(
            captured.bid_tables["BidHotLinks"],
            [{"UID": "301", "BidUID": "1", "BidPageViewUID": "201"}],
        )
        self.assertEqual(len(cab_calls), 1)
        image_archive_names = [
            name for name in cab_calls[0][1] if name.startswith("TempImages!.tmp\\")
        ]
        self.assertEqual(len(image_archive_names), 2)
        self.assertEqual(len(set(image_archive_names)), 2)
        self.assertCountEqual(image_archive_names, page_paths)
        archive_sources = dict(zip(cab_calls[0][1], cab_calls[0][0], strict=False))
        self.assertEqual(archive_sources[page_paths[0]], str(first.resolve()))
        self.assertEqual(archive_sources[page_paths[1]], str(second.resolve()))
        self.assertEqual(
            [row["UID"] for row in captured.bid_tables["BidPages"]], ["10", "11"]
        )
        self.assertEqual(captured.bid_row, {"UID": "1", "JobName": "Corpus Workflow"})
