import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.infrastructure.mdb.importers import (
    osp_importer as osp_importer_module,
)
from ost_visualizer.infrastructure.mdb.importers.osp_importer import OspImporter
from tests.helpers import skips
from tests.helpers.import_workflow import (
    FakeImporter as _import_workflow_FakeImporter,
    InspectingImporter as _import_workflow_InspectingImporter,
    _write_legacy_ansi_cab as _import_workflow__write_legacy_ansi_cab,
    _write_osp_page_xml_text as _import_workflow__write_osp_page_xml_text,
)

_LONG_PATH_LENGTH = 300
_LONG_TEMP_FOLDER_LENGTH = 180


_REAL_MKDIR = Path.mkdir
_REAL_MKDTEMP = tempfile.mkdtemp
_LONG_PATH_PREFIX = "\\\\?\\"


def _plain(path):
    text = str(path)
    return Path(text.removeprefix(_LONG_PATH_PREFIX))


class OspNativeCabImportTests(unittest.TestCase):
    def _import_unicode_package(self, tmp_path, temp_parent):
        project_name = "26-061 412 \u2013 Corporate Lot K, KS"
        ost_member = f"{project_name}.ost"
        image_member = (
            "TempImages!.tmp\\1 Estimates through 1-12-2015\\2026\\"
            f"{project_name}\\01. Drawings\\A0-0.0.pdf"
        )
        source_image_path = (
            "Q:\\1 Estimates through 1-12-2015\\2026\\"
            f"{project_name}\\01. Drawings\\A0-0.0.pdf"
        )
        ost_xml = _import_workflow__write_osp_page_xml_text(source_image_path).encode(
            "utf-8"
        )
        osp_path = tmp_path / f"{project_name}.osp"
        _import_workflow__write_legacy_ansi_cab(
            osp_path,
            [(ost_member, ost_xml), (image_member, b"%PDF-1.4 fixture")],
        )
        self.assertEqual(
            list(osp_importer_module.ost_cab.list_cab(str(osp_path))),
            [ost_member, image_member],
        )
        working_dir = tmp_path / "working"
        made = []

        def recording_mkdtemp(*args, **kwargs):
            path = _REAL_MKDTEMP(*args, **kwargs)
            made.append(Path(path))
            return path

        with (
            patch.object(
                osp_importer_module, "get_default_working_dir", return_value=working_dir
            ),
            patch.object(
                osp_importer_module.tempfile,
                "gettempdir",
                return_value=str(temp_parent),
            ),
            patch.object(
                osp_importer_module.tempfile, "mkdtemp", side_effect=recording_mkdtemp
            ),
            patch.object(
                Path, "mkdir", autospec=True, side_effect=_REAL_MKDIR
            ) as mkdir,
        ):
            mdb_importer = _import_workflow_InspectingImporter()
            self.assertTrue(
                OspImporter(mdb_importer).import_osp(
                    str(osp_path), "target.mdb", "project-1"
                )
            )
            sql_importer = _import_workflow_InspectingImporter()
            self.assertEqual(
                OspImporter(sql_importer).import_osp_mutation(
                    str(osp_path), "target.sql", "project-1", object()
                ),
                {"bid_uids": {"source": "target"}},
            )
        created = [_plain(call.args[0]) for call in mkdir.call_args_list]
        created += [_plain(path) for path in made]
        return mdb_importer, sql_importer, created

    def test_osp_imports_legacy_ansi_members_from_unicode_archive_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mdb_importer, sql_importer, created = self._import_unicode_package(
                tmp_path, tmp_path / "temp"
            )
            self.assertTrue(created)
            for path in created:
                self.assertTrue(path.resolve().is_relative_to(tmp_path.resolve()), path)
            self.assertEqual(
                mdb_importer.imported_image_contents[0], b"%PDF-1.4 fixture"
            )
            self.assertEqual(
                sql_importer.imported_image_contents[0], b"%PDF-1.4 fixture"
            )
            self.assertEqual(mdb_importer.calls[0][0], "ost")
            self.assertEqual(sql_importer.calls[0][0], "ost_mutation")

    @skips.requires_windows
    def test_long_member_paths_are_read_from_the_normal_temp_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            temp_parent = tmp_path / (
                "t" * (_LONG_TEMP_FOLDER_LENGTH - len(str(tmp_path)))
            )
            mdb_importer, sql_importer, created = self._import_unicode_package(
                tmp_path, temp_parent
            )
            extraction_dirs = [
                path for path in created if path.name.startswith("ostv_osp_")
            ]
            self.assertTrue(extraction_dirs)
            for path in extraction_dirs:
                self.assertEqual(path.parent, temp_parent)
            for path in created:
                self.assertTrue(path.is_relative_to(tmp_path), path)
            self.assertEqual(list(temp_parent.iterdir()), [])
            for importer in (mdb_importer, sql_importer):
                self.assertEqual(
                    importer.imported_image_contents, [b"%PDF-1.4 fixture"]
                )

    def test_invalid_osp_stops_before_mdb_or_sql_import_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            osp_path = Path(tmp) / "invalid \u2013 package.osp"
            _import_workflow__write_legacy_ansi_cab(
                osp_path, [("not-a-project.txt", b"invalid")]
            )
            importer = _import_workflow_FakeImporter()
            osp_importer = OspImporter(importer)
            with self.assertLogs(osp_importer_module.logger, level="ERROR"):
                self.assertFalse(
                    osp_importer.import_osp(str(osp_path), "target.mdb", "project-1")
                )
            with (
                self.assertLogs(osp_importer_module.logger, level="ERROR") as logs,
                self.assertRaisesRegex(
                    ValueError,
                    "The OSP file is damaged or uses an unsupported format",
                ) as refused,
            ):
                osp_importer.import_osp_mutation(
                    str(osp_path), "target.sql", "project-1", object()
                )
            self.assertIn(
                "exactly one top-level .ost file", str(refused.exception.__cause__)
            )
            self.assertEqual(
                logs.records[0].getMessage(),
                f"Cannot import OSP {osp_path}: _OspFormatError",
            )
            self.assertEqual(importer.calls, [])

    def test_native_cab_round_trip_preserves_utf8_paths_and_member_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source_path = tmp_path / "source \u2013 drawing.pdf"
            source_path.write_bytes(b"%PDF-1.4 unicode")
            osp_path = tmp_path / "export \u2013 project.osp"
            member_name = "TempImages!.tmp\\source \u2013 drawing.pdf"
            self.assertTrue(
                osp_importer_module.ost_cab.create_cab_with_names(
                    [str(source_path)], [member_name], str(osp_path)
                )
            )
            self.assertEqual(
                list(osp_importer_module.ost_cab.list_cab(str(osp_path))),
                [member_name],
            )
            extract_path = tmp_path / "extracted \u2013 project"
            (extract_path / "TempImages!.tmp").mkdir(parents=True)
            self.assertTrue(
                osp_importer_module.ost_cab.extract_cab(
                    str(osp_path), str(extract_path)
                )
            )
            self.assertEqual(
                (
                    extract_path / "TempImages!.tmp" / "source \u2013 drawing.pdf"
                ).read_bytes(),
                b"%PDF-1.4 unicode",
            )

    def test_native_cab_keeps_every_file_and_refuses_a_damaged_package(self):
        cab = osp_importer_module.ost_cab
        contents = {
            "Project.ost": b"<XML_ROOT />" * 9_000,
            "empty.pdf": b"",
            "plan.pdf": bytes(range(256)) * 400,
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for name, content in contents.items():
                (tmp_path / name).write_bytes(content)
            package = tmp_path / "package.osp"
            sources = [str(tmp_path / name) for name in contents]
            self.assertTrue(
                cab.create_cab_with_names(sources, list(contents), str(package))
            )
            extracted = tmp_path / "extracted"
            extracted.mkdir()
            self.assertTrue(cab.extract_cab(str(package), str(extracted)))
            self.assertEqual(
                {path.name: path.read_bytes() for path in extracted.iterdir()},
                contents,
            )
            whole = package.read_bytes()
            damaged = tmp_path / "damaged.osp"
            for size in (len(whole) - 1, len(whole) * 3 // 4):
                with self.subTest(size=size):
                    damaged.write_bytes(whole[:size])
                    self.assertFalse(cab.extract_cab(str(damaged), str(extracted)))

    def test_native_cab_reports_a_package_that_cannot_be_made(self):
        cab = osp_importer_module.ost_cab
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "plan.pdf"
            source.write_bytes(b"plan")
            for case, sources, names, package in (
                (
                    "missing file",
                    [tmp_path / "gone.pdf"],
                    ["gone.pdf"],
                    tmp_path / "a.osp",
                ),
                (
                    "more files than names",
                    [source, source],
                    ["plan.pdf"],
                    tmp_path / "a.osp",
                ),
                (
                    "missing folder",
                    [source],
                    ["plan.pdf"],
                    tmp_path / "gone" / "a.osp",
                ),
            ):
                with self.subTest(case=case):
                    self.assertFalse(
                        cab.create_cab_with_names(
                            [str(path) for path in sources], names, str(package)
                        )
                    )

    @skips.requires_windows
    def test_native_cab_resolves_identical_members_from_long_local_paths(self):
        member_names = ["Project name; 50% (CD).OST", "BidTrans.xml"]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_osp = tmp_path / "Package name; spaces (local).osp"
            _import_workflow__write_legacy_ansi_cab(
                local_osp,
                [(member_names[0], b"<XML_ROOT />"), (member_names[1], b"<XML />")],
            )
            long_parent = tmp_path
            segment_index = 0
            while len(str(long_parent / local_osp.name)) < _LONG_PATH_LENGTH:
                long_parent /= (
                    f"network-style segment {segment_index}; spaces (punctuation)"
                )
                segment_index += 1
            extended_long_parent = Path("\\\\?\\" + str(long_parent))
            extended_long_parent.mkdir(parents=True)
            extended_long_osp = extended_long_parent / local_osp.name
            shutil.copyfile(local_osp, extended_long_osp)
            path_forms = (
                str(local_osp),
                "\\\\?\\" + str(local_osp),
                str(extended_long_osp)[4:],
                str(extended_long_osp),
            )
            expected_package = None
            for source_path in path_forms:
                with self.subTest(source_path=source_path):
                    names = list(osp_importer_module.ost_cab.list_cab(source_path))
                    self.assertEqual(names, member_names)
                    package = osp_importer_module._inspect_package(names)
                    if expected_package is None:
                        expected_package = package
                    self.assertEqual(package, expected_package)
            self.assertEqual(local_osp.read_bytes(), extended_long_osp.read_bytes())

    @skips.requires_windows
    def test_native_cab_resolves_and_extracts_identically_from_unc_forms(self):
        member_names = ["Project name; 50% (CD).ost", "BidTrans.xml"]
        ost_contents = b"<XML_ROOT />"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            local_osp = tmp_path / "Package name; spaces (network).osp"
            _import_workflow__write_legacy_ansi_cab(
                local_osp,
                [(member_names[0], ost_contents), (member_names[1], b"<XML />")],
            )
            long_parent = tmp_path
            segment_index = 0
            while len(str(long_parent / local_osp.name)) < _LONG_PATH_LENGTH:
                long_parent /= (
                    f"network-style segment {segment_index}; spaces (punctuation)"
                )
                segment_index += 1
            extended_long_parent = Path("\\\\?\\" + str(long_parent))
            extended_long_parent.mkdir(parents=True)
            extended_long_osp = extended_long_parent / local_osp.name
            shutil.copyfile(local_osp, extended_long_osp)
            drive_share = f"{tmp_path.drive[0]}$"

            def as_unc(path: Path, *, extended: bool) -> str:
                normal_path = str(path)
                normal_path = normal_path.removeprefix("\\\\?\\")
                relative_path = normal_path[len(tmp_path.drive) :]
                prefix = "\\\\?\\UNC\\localhost\\" if extended else "\\\\localhost\\"
                return prefix + drive_share + relative_path

            short_unc = as_unc(local_osp, extended=False)
            if not Path(short_unc).is_file():
                skips.skip_now(skips.ADMIN_SHARE)
            path_forms = (
                str(local_osp),
                short_unc,
                as_unc(local_osp, extended=True),
                as_unc(extended_long_osp, extended=False),
                as_unc(extended_long_osp, extended=True),
            )
            expected_package = None
            for index, source_path in enumerate(path_forms):
                with self.subTest(source_path=source_path):
                    names = list(osp_importer_module.ost_cab.list_cab(source_path))
                    self.assertEqual(names, member_names)
                    package = osp_importer_module._inspect_package(names)
                    if expected_package is None:
                        expected_package = package
                    self.assertEqual(package, expected_package)
                    output_dir = tmp_path / f"extracted {index}; output"
                    output_dir.mkdir()
                    self.assertTrue(
                        osp_importer_module.ost_cab.extract_cab(
                            source_path, str(output_dir)
                        )
                    )
                    self.assertEqual(
                        (output_dir / member_names[0]).read_bytes(), ost_contents
                    )
            self.assertEqual(local_osp.read_bytes(), extended_long_osp.read_bytes())
