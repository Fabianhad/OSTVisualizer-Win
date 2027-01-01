import _winapi
import dataclasses
import hashlib
import os
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import patch

from ost_visualizer.application.dtos.import_result import ImportStatus
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ost_visualizer.infrastructure.mdb.importers import (
    osp_importer as osp_importer_module,
)
from ost_visualizer.infrastructure.mdb.importers.osp_importer import OspImporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.xml_documents import (
    parse_xml_file,
    parse_xml_text,
)
from ost_visualizer.shared.texts import (
    OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED,
    OSP_IMPORTER_MESSAGE_THE_PATH_OF_THE_WINDOWS_TEMPORARY_FOLDER,
)
from tests.helpers import skips
from tests.helpers.hostile_xml import hostile_documents
from tests.helpers.import_workflow import (
    FakeImporter as _import_workflow_FakeImporter,
    FakeOspCab as _import_workflow_FakeOspCab,
    _write_osp_page_xml as _import_workflow__write_osp_page_xml,
    _write_osp_page_xml_text as _import_workflow__write_osp_page_xml_text,
    _write_packaged_image as _import_workflow__write_packaged_image,
    hostile_cab_member_names as _import_workflow_hostile_cab_member_names,
)

_FAILING_COPY_CALL = 2


_LONG_PICTURE_NAME = "a" * 100 + ".pdf"
_WINDOWS_PATH_LIMIT = 240
_LONGEST_FOLDER_NAME = 60


def _cab_listing_unreadable() -> OSError:
    return OSError("cab listing unreadable")


def _cleanup_blocked() -> OSError:
    return OSError("cleanup blocked")


def _importer_exploded() -> RuntimeError:
    return RuntimeError("importer exploded")


def _disk_full() -> OSError:
    return OSError("disk full")


def _folder_outside_the_test(path) -> AssertionError:
    return AssertionError(f"folder outside the test: {path}")


class _StagedOstRecorder(_import_workflow_FakeImporter):
    def __init__(self):
        super().__init__()
        self.staged = []

    def import_ost(self, source_path, target_path, project_uid=None):
        path = Path(source_path)
        self.staged.append((path, path.is_file(), path.read_text(encoding="utf-8")))
        return super().import_ost(source_path, target_path, project_uid)


class _FailingExtractCab(_import_workflow_FakeOspCab):
    def extract_cab(self, source_path, output_dir):
        self.extract_calls.append(output_dir)
        return False


def _refusal(member_names):
    with unittest.TestCase().assertRaises(
        osp_importer_module._OspFormatError
    ) as caught:
        osp_importer_module._inspect_package(member_names)
    return str(caught.exception)


def _extraction_damage():
    with (
        unittest.TestCase().assertRaises(osp_importer_module._OspFormatError) as caught,
        OspImporter(_import_workflow_FakeImporter())._extracted_ost("source.osp"),
    ):
        pass
    return str(caught.exception)


def _image_members(*member_names):
    return osp_importer_module._inspect_package(
        ["Project.ost", *member_names]
    ).image_members_by_path


class OspImporterHelperTests(unittest.TestCase):
    def test_extract_output_dir_uses_the_extended_windows_prefix_once(self):
        def output(resolved):
            return osp_importer_module._cab_extract_output_dir(
                SimpleNamespace(resolve=lambda: resolved)
            )

        cases = {
            "C:\\work\\osp": "\\\\?\\C:\\work\\osp",
            "\\\\?\\C:\\work\\osp": "\\\\?\\C:\\work\\osp",
            "\\\\server\\share\\osp": "\\\\?\\UNC\\server\\share\\osp",
        }
        with patch.object(osp_importer_module.os, "name", "nt"):
            for resolved, expected in cases.items():
                with self.subTest(path=resolved):
                    self.assertEqual(output(resolved), expected)
        with patch.object(osp_importer_module.os, "name", "posix"):
            self.assertEqual(output("/home/estimator/osp"), "/home/estimator/osp")

    def test_only_non_empty_relative_cab_member_names_are_safe(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for unsafe in (None, 5, b"plan.png", "", "/abs.png", "C:\\x.png", "..\\x"):
            with self.subTest(name=unsafe):
                self.assertFalse(safe(unsafe))
        self.assertTrue(safe("TempImages!.tmp/plan.png"))

    def test_extract_roots_must_stay_under_the_windows_path_limit(self):
        root = Path("C:\\t")
        member = "m" * (239 - len(str(root)) - 1)
        self.assertEqual(len(str(root / member)), 239)
        safe = osp_importer_module._is_safe_extract_root
        with patch.object(osp_importer_module.os, "name", "nt"):
            self.assertTrue(safe(root, ("short", member)))
            self.assertFalse(safe(root, ("short", member + "m")))
            self.assertFalse(safe(root, (member + "m", "short")))
        with patch.object(osp_importer_module.os, "name", "posix"):
            self.assertTrue(safe(root, (member + "m" * 500,)))

    def test_image_references_match_the_deepest_member_suffix(self):
        members = _image_members(
            "TempImages!.tmp\\b.pdf",
            "TempImages!.tmp\\a\\b.pdf",
            "TempImages!.tmp\\x\\y\\z.pdf",
        )
        resolve = osp_importer_module._resolve_image_member
        cases = {
            "a\\b.pdf": "TempImages!.tmp\\a\\b.pdf",
            "C:\\plans\\a\\b.pdf": "TempImages!.tmp\\a\\b.pdf",
            "C:/plans/other/b.pdf": "TempImages!.tmp\\b.pdf",
            "z.pdf": None,
            "y\\z.pdf": None,
            "x\\y\\z.pdf": "TempImages!.tmp\\x\\y\\z.pdf",
            "TempImages!.tmp\\A\\B.PDF": "TempImages!.tmp\\a\\b.pdf",
            "TempImages!.tmp\\missing.pdf": None,
        }
        for reference, expected in cases.items():
            with self.subTest(reference=reference):
                self.assertEqual(resolve(reference, members), expected)

    def test_image_paths_are_rewritten_only_for_copied_references(self):
        original = (
            "<Root><BidPage ImagePath='C:\\a.png' OverlayImagePath='C:\\b.png'/>"
            "<BidPage ImagePath=''/><BidPage/><BidPage ImagePath='C:\\other.png'/></Root>"
        )
        with tempfile.TemporaryDirectory() as folder:
            ost_path = Path(folder, "Project.ost")
            ost_path.write_text(original, encoding="utf-8")
            tree = parse_xml_file(ost_path)
            importer = OspImporter(_import_workflow_FakeImporter())
            importer._rewrite_image_paths(tree, ost_path, {"C:\\zzz.png": "D:\\x.png"})
            self.assertEqual(ost_path.read_text(encoding="utf-8"), original)
            importer._rewrite_image_paths(
                tree,
                ost_path,
                {
                    "C:\\a.png": "D:\\one.png",
                    "C:\\b.png": "D:\\two.png",
                    "": "D:\\blank.png",
                },
            )
            pages = parse_xml_file(ost_path).getroot().findall("BidPage")
            self.assertEqual(
                [
                    (page.get("ImagePath"), page.get("OverlayImagePath"))
                    for page in pages
                ],
                [
                    ("D:\\one.png", "D:\\two.png"),
                    ("", None),
                    (None, None),
                    ("C:\\other.png", None),
                ],
            )
            self.assertTrue(ost_path.read_text(encoding="utf-8").startswith("<Root>"))

    def test_a_failed_temp_folder_removal_is_logged_with_the_type_of_its_cause(self):
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.object(
                    osp_importer_module.shutil,
                    "rmtree",
                    side_effect=PermissionError("locked"),
                ),
                self.assertLogs(osp_importer_module.logger, level="WARNING") as logs,
            ):
                osp_importer_module._remove_temp_tree(Path(folder))
            self.assertEqual(len(logs.records), 1)
            self.assertIsNone(logs.records[0].exc_info)
            self.assertEqual(
                logs.records[0].getMessage(),
                "Failed to remove temporary OSP extraction directory "
                f"{folder}: PermissionError",
            )
            with (
                patch.object(
                    osp_importer_module.shutil,
                    "rmtree",
                    side_effect=FileNotFoundError(),
                ),
                self.assertNoLogs(osp_importer_module.logger, level="WARNING"),
            ):
                osp_importer_module._remove_temp_tree(Path(folder))

    def test_member_parent_folders_are_created_once_and_nested(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            member = "TempImages!.tmp\\sheets\\level 1\\plan.pdf"
            for _attempt in range(2):
                osp_importer_module._create_cab_member_parent_dir(root, member)
            self.assertTrue((root / "TempImages!.tmp" / "sheets" / "level 1").is_dir())
            self.assertEqual(
                osp_importer_module._cab_member_path(root, member),
                root / "TempImages!.tmp" / "sheets" / "level 1" / "plan.pdf",
            )

    def test_staged_image_locations_are_flat_or_addressed_by_member_name(self):
        relative = osp_importer_module._image_destination_relative_path
        self.assertEqual(relative("TempImages!.tmp\\plan.pdf"), Path("plan.pdf"))
        deep = "TempImages!.tmp\\Sheets\\Plan.pdf"
        digest = hashlib.sha1(
            deep.casefold().encode("utf-8"), usedforsecurity=False
        ).hexdigest()[:16]
        self.assertEqual(relative(deep), Path("Images") / digest / "Plan.pdf")
        self.assertEqual(len(digest), 16)

    def test_conflicting_image_names_get_a_content_digest_suffix_that_grows(self):
        resolve = osp_importer_module._non_conflicting_image_destination
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.png"
            source.write_bytes(b"new image")
            digest = hashlib.sha256(b"new image").hexdigest()
            destination = root / "plan.png"
            self.assertEqual(resolve(source, destination), destination)
            destination.write_bytes(b"old")
            names = []
            for length in (16, 32, len(digest)):
                candidate = resolve(source, destination)
                names.append(candidate.name)
                self.assertEqual(candidate.name, f"plan-{digest[:length]}.png")
                candidate.write_bytes(b"different %d" % length)
            with self.assertRaises(osp_importer_module._OspFormatError):
                resolve(source, destination)
            reusable = root / names[1]
            reusable.write_bytes(b"new image")
            self.assertEqual(resolve(source, destination), reusable)
            destination.write_bytes(b"new image")
            self.assertEqual(resolve(source, destination), destination)

    def test_a_destination_that_is_not_a_regular_file_counts_as_different_content(
        self,
    ):
        same = osp_importer_module._files_have_same_content
        resolve = osp_importer_module._non_conflicting_image_destination
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.png"
            source.write_bytes(b"")
            digest = hashlib.sha256(b"").hexdigest()
            destination = root / "plan.png"
            destination.mkdir()
            self.assertFalse(same(source, destination))
            candidate = resolve(source, destination)
            self.assertEqual(candidate.name, f"plan-{digest[:16]}.png")
            candidate.mkdir()
            self.assertEqual(
                resolve(source, destination).name, f"plan-{digest[:32]}.png"
            )
            self.assertTrue(destination.is_dir())
            self.assertEqual(
                sorted(p.name for p in root.iterdir()),
                sorted(["source.png", "plan.png", candidate.name]),
            )

    def test_large_files_are_compared_and_hashed_across_chunk_boundaries(self):
        chunk = 1024 * 1024
        same = osp_importer_module._files_have_same_content
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def write(name, content):
                path = root / name
                path.write_bytes(content)
                return path

            base = b"\x01" * (2 * chunk + 10)
            first = write("first.bin", base)
            self.assertTrue(same(first, write("copy.bin", base)))
            self.assertFalse(same(first, write("last.bin", base[:-1] + b"\x02")))
            self.assertFalse(
                same(
                    first,
                    write("mid.bin", base[: chunk + 5] + b"\x02" + base[chunk + 6 :]),
                )
            )
            self.assertFalse(same(first, write("short.bin", base[:-1])))
            exact = write("exact.bin", b"\x03" * chunk)
            self.assertTrue(same(exact, write("exact2.bin", b"\x03" * chunk)))
            self.assertTrue(same(write("empty.bin", b""), write("empty2.bin", b"")))
            self.assertEqual(
                osp_importer_module._file_content_digest(first),
                hashlib.sha256(base).hexdigest(),
            )


class OspImporterImageAndPackageTests(unittest.TestCase):
    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def test_osp_import_extracts_cab_with_windows_extended_output_path(self):
        fake_cab = _import_workflow_FakeOspCab()
        importer = _StagedOstRecorder()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            self.assertIs(
                OspImporter(importer).import_osp(
                    "source.osp", "target.mdb", "project-1"
                ),
                True,
            )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertEqual(len(fake_cab.extract_calls), 1)
        if osp_importer_module.os.name == "nt":
            self.assertTrue(fake_cab.extract_calls[0].startswith("\\\\?\\"))
        self.assertEqual(len(importer.calls), 1)
        self.assertEqual(importer.calls[0][0], "ost")
        self.assertEqual(importer.calls[0][2:], ("target.mdb", "project-1"))
        staged_path, staged_existed, staged_text = importer.staged[0]
        self.assertEqual(staged_path.name, "Project.ost")
        # The fake extractor receives the resolved folder (a mapped drive such as
        # a ``subst`` letter resolves to its real location), so compare resolved.
        self.assertEqual(staged_path.parent.resolve(), fake_cab.root.resolve())
        self.assertTrue(staged_existed)
        self.assertEqual(staged_text, "<XML_ROOT />")
        self.assertFalse(fake_cab.root.exists())

    def test_a_damaged_package_reaches_the_queued_import_as_a_user_sentence(self):
        fake_cab = _FailingExtractCab()
        importer = _import_workflow_FakeImporter()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            with (
                self.assertLogs(osp_importer_module.logger, level="ERROR") as logs,
                self.assertRaises(ValueError) as caught,
            ):
                OspImporter(importer).import_osp_mutation(
                    "source.osp", "target.sql", "project-1", None
                )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertEqual(
            str(caught.exception), OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED
        )
        self.assertNotIsInstance(caught.exception, osp_importer_module._OspFormatError)
        self.assertIn("could not be extracted", str(caught.exception.__cause__))
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["Cannot import OSP source.osp: _OspFormatError"],
        )
        self.assertEqual(importer.calls, [])

    def test_osp_import_extraction_failure_fails_import_and_cleans_temp_files(self):
        fake_cab = _FailingExtractCab()
        importer = _import_workflow_FakeImporter()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            with self.assertLogs(osp_importer_module.logger, level="ERROR") as logs:
                result = OspImporter(importer).import_osp(
                    "source.osp", "target.mdb", "project-1"
                )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertFalse(result)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["Cannot import OSP source.osp: _OspFormatError"],
        )
        self.assertEqual(importer.calls, [])
        self.assertEqual(len(fake_cab.extract_calls), 1)
        extracted_root = Path(fake_cab._normal_windows_path(fake_cab.extract_calls[0]))
        self.assertFalse(extracted_root.exists())

    def test_osp_import_unexpected_importer_failure_returns_false_and_cleans_temp_files(
        self,
    ):
        class RaisingImporter(_import_workflow_FakeImporter):
            def import_ost(self, source_path, target_path, project_uid=None):
                raise _importer_exploded()

        fake_cab = _import_workflow_FakeOspCab()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            with self.assertLogs(osp_importer_module.logger, level="ERROR") as logs:
                result = OspImporter(RaisingImporter()).import_osp(
                    "source.osp", "target.mdb", "project-1"
                )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertFalse(result)
        self.assertIn("Unexpected OSP import failure", "\n".join(logs.output))
        self.assertNotIn(str(_importer_exploded()), "\n".join(logs.output))
        self.assertFalse(fake_cab.root.exists())

    def test_osp_mutation_uses_shared_extraction_and_cleans_temp_files(self):
        fake_cab = _import_workflow_FakeOspCab()
        importer = _import_workflow_FakeImporter()
        recorder = object()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            result = OspImporter(importer).import_osp_mutation(
                "source.osp", "target.sql", "project-1", recorder
            )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertEqual(result, {"bid_uids": {"source": "target"}})
        self.assertEqual(len(importer.calls), 1)
        self.assertEqual(importer.calls[0][0], "ost_mutation")
        self.assertEqual(importer.calls[0][2:], ("target.sql", "project-1", recorder))
        self.assertFalse(fake_cab.root.exists())

    def test_osp_mutation_propagates_package_errors_and_cleans_temp_files(self):
        original_cab = osp_importer_module.ost_cab
        try:
            invalid = _import_workflow_FakeOspCab(names=["First.ost", "Second.ost"])
            importer = _import_workflow_FakeImporter()
            osp_importer_module.ost_cab = invalid
            with (
                self.assertLogs(osp_importer_module.logger, "ERROR") as logs,
                self.assertRaisesRegex(
                    ValueError, OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED
                ) as caught,
            ):
                OspImporter(importer).import_osp_mutation(
                    "source.osp", "target.sql", "project-1", object()
                )
            self.assertIn("exactly one top-level .ost", str(caught.exception.__cause__))
            self.assertNotIn("exactly one top-level .ost", "\n".join(logs.output))
            self.assertEqual(invalid.extract_calls, [])
            corrupt = _import_workflow_FakeOspCab(ost_xml="<XML_ROOT>")
            osp_importer_module.ost_cab = corrupt
            with (
                self.assertLogs(osp_importer_module.logger, "ERROR"),
                self.assertRaisesRegex(
                    ValueError, OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED
                ),
            ):
                OspImporter(importer).import_osp_mutation(
                    "source.osp", "target.sql", "project-1", object()
                )
            self.assertFalse(corrupt.root.exists())
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertEqual(importer.calls, [])

    def test_osp_import_rejects_unsafe_cab_member_paths_before_extraction(self):
        folder = self._folder()
        unsafe_names = (
            *_import_workflow_hostile_cab_member_names(
                folder / "outside", folder / "extract"
            ).values(),
            "\\\\server\\share\\payload.ost",
            "payload.ost:stream",
            ".",
        )
        original_cab = osp_importer_module.ost_cab
        try:
            for unsafe_name in unsafe_names:
                with self.subTest(member_name=unsafe_name):
                    fake_cab = _import_workflow_FakeOspCab(
                        names=["Project.ost", unsafe_name]
                    )
                    importer = _import_workflow_FakeImporter()
                    osp_importer_module.ost_cab = fake_cab
                    with self.assertLogs(
                        osp_importer_module.logger, level="ERROR"
                    ) as logs:
                        result = OspImporter(importer).import_osp(
                            "source.osp", "target.mdb", "project-1"
                        )
                    self.assertFalse(result)
                    self.assertIn("_OspFormatError", logs.records[0].getMessage())
                    self.assertIn("unsafe CAB member path", _refusal(fake_cab.names))
                    self.assertEqual(fake_cab.extract_calls, [])
                    self.assertEqual(importer.calls, [])
        finally:
            osp_importer_module.ost_cab = original_cab

    def test_osp_import_requires_exactly_one_top_level_ost_member(self):
        archive_members = (
            ([], "found 0"),
            (["First.ost", "Second.ost"], "found 2"),
            (["nested\\Project.ost"], "found 0"),
        )
        original_cab = osp_importer_module.ost_cab
        try:
            for names, expected_count in archive_members:
                with self.subTest(names=names):
                    fake_cab = _import_workflow_FakeOspCab(names=names)
                    importer = _import_workflow_FakeImporter()
                    osp_importer_module.ost_cab = fake_cab
                    with self.assertLogs(
                        osp_importer_module.logger, level="ERROR"
                    ) as logs:
                        result = OspImporter(importer).import_osp(
                            "source.osp", "target.mdb", "project-1"
                        )
                    self.assertFalse(result)
                    self.assertIn(
                        f"exactly one top-level .ost file; {expected_count}",
                        _refusal(names),
                    )
                    self.assertIn("_OspFormatError", logs.records[0].getMessage())
                    self.assertEqual(fake_cab.extract_calls, [])
                    self.assertEqual(importer.calls, [])
        finally:
            osp_importer_module.ost_cab = original_cab

    def test_osp_import_cleanup_failure_does_not_fail_successful_import(self):
        fake_cab = _import_workflow_FakeOspCab()
        importer = _import_workflow_FakeImporter()
        original_cab = osp_importer_module.ost_cab
        original_rmtree = osp_importer_module.shutil.rmtree

        def failing_rmtree(_path):
            raise _cleanup_blocked()

        try:
            osp_importer_module.ost_cab = fake_cab
            osp_importer_module.shutil.rmtree = failing_rmtree
            with self.assertLogs(osp_importer_module.logger, level="WARNING") as logs:
                self.assertIs(
                    OspImporter(importer).import_osp(
                        "source.osp", "target.mdb", "project-1"
                    ),
                    True,
                )
        finally:
            osp_importer_module.ost_cab = original_cab
            osp_importer_module.shutil.rmtree = original_rmtree
            if fake_cab.root and fake_cab.root.exists():
                original_rmtree(fake_cab.root)
        self.assertIn(
            "Failed to remove temporary OSP extraction directory",
            "\n".join(logs.output),
        )
        self.assertEqual(len(importer.calls), 1)
        self.assertEqual(importer.calls[0][0], "ost")

    def test_osp_import_accepts_nested_legacy_visualizer_layout(self):
        nested_member = "TempImages!.tmp\\generated-folder\\sheet.pdf"
        fake_cab = _import_workflow_FakeOspCab(names=["Project.ost", nested_member])
        importer = _import_workflow_FakeImporter()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            result = OspImporter(importer).import_osp(
                "legacy.osp", "target.mdb", "project-1"
            )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertIs(result, True)
        self.assertEqual(len(fake_cab.extract_calls), 1)
        self.assertEqual(len(importer.calls), 1)

    def test_osp_import_rejects_unsupported_members_under_temp_images_root(self):
        original_cab = osp_importer_module.ost_cab
        try:
            for member in ("TempImages!.tmp\\notes.txt", "tempimages!.TMP"):
                with self.subTest(member=member):
                    fake_cab = _import_workflow_FakeOspCab(
                        names=["Project.ost", member]
                    )
                    importer = _import_workflow_FakeImporter()
                    osp_importer_module.ost_cab = fake_cab
                    with self.assertLogs(
                        osp_importer_module.logger, level="ERROR"
                    ) as logs:
                        result = OspImporter(importer).import_osp(
                            "legacy.osp", "target.mdb", "project-1"
                        )
                    self.assertFalse(result)
                    self.assertIn(
                        "unsupported member under TempImages!.tmp",
                        _refusal(fake_cab.names),
                    )
                    self.assertIn("_OspFormatError", logs.records[0].getMessage())
                    self.assertEqual(fake_cab.extract_calls, [])
                    self.assertEqual(importer.calls, [])
        finally:
            osp_importer_module.ost_cab = original_cab

    def test_osp_import_uses_same_flat_lookup_for_original_and_visualizer_paths(self):
        member_name = "TempImages!.tmp\\A00.00.pdf"
        image_paths = (
            "C:\\OCS Documents\\OST\\Project\\A00.00.pdf",
            member_name,
        )
        for source_path in image_paths:
            with (
                self.subTest(source_path=source_path),
                tempfile.TemporaryDirectory() as tmp,
            ):
                tmp_path = Path(tmp)
                _import_workflow__write_packaged_image(
                    tmp_path, member_name, b"packaged"
                )
                ost_path = tmp_path / "Project.ost"
                _import_workflow__write_osp_page_xml(ost_path, source_path)
                dest_dir = tmp_path / "dest"
                OspImporter(_import_workflow_FakeImporter())._extract_images(
                    tmp_path,
                    ost_path,
                    dest_dir,
                    _image_members(member_name),
                )
                dest_path = dest_dir / "A00.00.pdf"
                self.assertEqual(dest_path.read_bytes(), b"packaged")
                rewritten = ost_path.read_text(encoding="utf-8")
                self.assertIn(str(dest_path), rewritten)
                self.assertNotIn(source_path, rewritten)

    def test_osp_import_resolves_page_and_overlay_images_from_flat_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            page_member = "TempImages!.tmp\\page.pdf"
            overlay_member = "TempImages!.tmp\\overlay.tif"
            _import_workflow__write_packaged_image(tmp_path, page_member, b"page")
            _import_workflow__write_packaged_image(tmp_path, overlay_member, b"overlay")
            ost_path = tmp_path / "Project.ost"
            ost_path.write_text(
                """
                <XML_ROOT><Bid><BidPages><BidPage
                  ImagePath="C:\\plans\\page.pdf"
                  OverlayImagePath="TempImages!.tmp\\overlay.tif"
                /></BidPages></Bid></XML_ROOT>
                """,
                encoding="utf-8",
            )
            dest_dir = tmp_path / "dest"
            OspImporter(_import_workflow_FakeImporter())._extract_images(
                tmp_path,
                ost_path,
                dest_dir,
                _image_members(page_member, overlay_member),
            )
            self.assertEqual((dest_dir / "page.pdf").read_bytes(), b"page")
            self.assertEqual((dest_dir / "overlay.tif").read_bytes(), b"overlay")
            rewritten = ost_path.read_text(encoding="utf-8")
            self.assertIn(str(dest_dir / "page.pdf"), rewritten)
            self.assertIn(str(dest_dir / "overlay.tif"), rewritten)

    def test_osp_import_does_not_overwrite_different_existing_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            member_name = "TempImages!.tmp\\sheet.pdf"
            _import_workflow__write_packaged_image(
                tmp_path, member_name, b"new drawing"
            )
            ost_path = tmp_path / "Project.ost"
            _import_workflow__write_osp_page_xml(ost_path, r"C:\plans\sheet.pdf")
            dest_dir = tmp_path / "dest"
            dest_dir.mkdir()
            original_path = dest_dir / "sheet.pdf"
            original_path.write_bytes(b"existing drawing")
            OspImporter(_import_workflow_FakeImporter())._extract_images(
                tmp_path,
                ost_path,
                dest_dir,
                _image_members(member_name),
            )
            self.assertEqual(original_path.read_bytes(), b"existing drawing")
            imported_paths = [
                path for path in dest_dir.glob("sheet-*.pdf") if path.is_file()
            ]
            self.assertEqual(len(imported_paths), 1)
            self.assertEqual(
                imported_paths[0].name,
                f"sheet-{hashlib.sha256(b'new drawing').hexdigest()[:16]}.pdf",
            )
            self.assertEqual(imported_paths[0].read_bytes(), b"new drawing")
            self.assertIn(str(imported_paths[0]), ost_path.read_text(encoding="utf-8"))

    def test_osp_import_reuses_identical_existing_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            member_name = "TempImages!.tmp\\sheet.pdf"
            _import_workflow__write_packaged_image(
                tmp_path, member_name, b"same drawing"
            )
            ost_path = tmp_path / "Project.ost"
            _import_workflow__write_osp_page_xml(ost_path, r"C:\plans\sheet.pdf")
            dest_dir = tmp_path / "dest"
            dest_dir.mkdir()
            existing_path = dest_dir / "sheet.pdf"
            existing_path.write_bytes(b"same drawing")
            OspImporter(_import_workflow_FakeImporter())._extract_images(
                tmp_path,
                ost_path,
                dest_dir,
                _image_members(member_name),
            )
            self.assertEqual(list(dest_dir.iterdir()), [existing_path])
            self.assertIn(str(existing_path), ost_path.read_text(encoding="utf-8"))

    def test_osp_import_resolves_most_specific_nested_member_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            flat_member = "TempImages!.tmp\\A701-D.pdf"
            nested_member = "TempImages!.tmp\\estimates\\project\\drawings\\A701-D.pdf"
            _import_workflow__write_packaged_image(tmp_path, flat_member, b"generated")
            _import_workflow__write_packaged_image(tmp_path, nested_member, b"original")
            generated_path = "C:\\OST\\Project\\A701-D.pdf"
            original_path = "Q:\\estimates\\project\\drawings\\A701-D.pdf"
            ost_path = tmp_path / "Project.ost"
            ost_path.write_text(
                f"""
                <XML_ROOT><Bid><BidPages><BidPage
                  ImagePath="{generated_path}"
                  OverlayImagePath="{original_path}"
                /></BidPages></Bid></XML_ROOT>
                """,
                encoding="utf-8",
            )
            dest_dir = tmp_path / "dest"
            OspImporter(_import_workflow_FakeImporter())._extract_images(
                tmp_path,
                ost_path,
                dest_dir,
                _image_members(flat_member, nested_member),
            )
            generated_dest = dest_dir / "A701-D.pdf"
            nested_destinations = list((dest_dir / "Images").glob("*/A701-D.pdf"))
            self.assertEqual(generated_dest.read_bytes(), b"generated")
            self.assertEqual(len(nested_destinations), 1)
            self.assertEqual(nested_destinations[0].read_bytes(), b"original")
            rewritten = ost_path.read_text(encoding="utf-8")
            self.assertIn(str(generated_dest), rewritten)
            self.assertIn(str(nested_destinations[0]), rewritten)

    def test_osp_image_member_resolution_prefers_deepest_match_in_any_member_order(
        self,
    ):
        flat_member = "TempImages!.tmp\\A701-D.pdf"
        mid_member = "TempImages!.tmp\\drawings\\A701-D.pdf"
        deep_member = "TempImages!.tmp\\estimates\\project\\drawings\\A701-D.pdf"
        reference = "Q:\\estimates\\project\\drawings\\A701-D.pdf"
        for members in (
            (flat_member, mid_member, deep_member),
            (deep_member, mid_member, flat_member),
            (mid_member, deep_member, flat_member),
        ):
            with self.subTest(members=members):
                self.assertEqual(
                    osp_importer_module._resolve_image_member(
                        reference, _image_members(*members)
                    ),
                    deep_member,
                )
        self.assertEqual(
            osp_importer_module._resolve_image_member(
                "C:\\other\\drawings\\A701-D.pdf",
                _image_members(deep_member, flat_member, mid_member),
            ),
            mid_member,
        )
        self.assertIsNone(
            osp_importer_module._resolve_image_member(
                "C:\\other\\A701-D.pdf", _image_members(deep_member, mid_member)
            )
        )

    def test_osp_import_does_not_fall_back_to_nested_basename(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            nested_member = "TempImages!.tmp\\first\\sheet.pdf"
            _import_workflow__write_packaged_image(tmp_path, nested_member, b"nested")
            source_path = "C:\\unrelated\\sheet.pdf"
            ost_path = tmp_path / "Project.ost"
            original_xml = _import_workflow__write_osp_page_xml(ost_path, source_path)
            dest_dir = tmp_path / "dest"
            with self.assertLogs(osp_importer_module.logger, level="WARNING") as logs:
                OspImporter(_import_workflow_FakeImporter())._extract_images(
                    tmp_path,
                    ost_path,
                    dest_dir,
                    _image_members(nested_member),
                )
            self.assertIn(
                "could not resolve 1 referenced image", "\n".join(logs.output)
            )
            self.assertEqual(ost_path.read_text(encoding="utf-8"), original_xml)
            self.assertFalse(dest_dir.exists())

    def test_osp_import_preserves_missing_image_reference_and_continues(self):
        source_path = "C:\\old\\folder\\missing.pdf"
        fake_cab = _import_workflow_FakeOspCab(
            ost_xml=_import_workflow__write_osp_page_xml_text(source_path)
        )
        importer = _StagedOstRecorder()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            with self.assertLogs(osp_importer_module.logger, level="WARNING") as logs:
                result = OspImporter(importer).import_osp(
                    "missing-image.osp", "target.mdb", "project-1"
                )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertIs(result, True)
        self.assertIn("could not resolve 1 referenced image", "\n".join(logs.output))
        self.assertEqual(len(importer.calls), 1)
        self.assertEqual(
            importer.staged[0][2],
            _import_workflow__write_osp_page_xml_text(source_path),
        )
        self.assertFalse(fake_cab.root.exists())

    def test_osp_import_rejects_case_insensitive_duplicate_members(self):
        fake_cab = _import_workflow_FakeOspCab(
            names=[
                "Project.ost",
                "TempImages!.tmp\\sheet.pdf",
                "tempimages!.TMP\\SHEET.PDF",
            ]
        )
        importer = _import_workflow_FakeImporter()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            with self.assertLogs(osp_importer_module.logger, level="ERROR") as logs:
                result = OspImporter(importer).import_osp(
                    "duplicates.osp", "target.mdb", "project-1"
                )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertFalse(result)
        self.assertIn("_OspFormatError", logs.records[0].getMessage())
        self.assertIn("duplicate or conflicting CAB member", _refusal(fake_cab.names))
        self.assertEqual(fake_cab.extract_calls, [])
        self.assertEqual(importer.calls, [])

    def test_the_log_of_a_refused_package_names_rows_without_their_text(self):
        text = "Customer Smith"
        fake_cab = _import_workflow_FakeOspCab(
            ost_xml=(
                '<XML_ROOT><Bid UID="1"><BidPages>'
                f'<BidPage UID="20" BidUID="1" MasterPageUID="{text}"/>'
                "</BidPages></Bid></XML_ROOT>"
            )
        )
        with (
            patch.object(osp_importer_module, "ost_cab", fake_cab),
            self.assertLogs("ost_visualizer", level="DEBUG") as logs,
        ):
            result = OspImporter(OstImporter(None)).import_osp(
                "refused.osp", "target.mdb", "project-1"
            )
        self.assertFalse(result)
        logged = "\n".join(logs.output)
        self.assertIn(
            "BidPages.UID=20 MasterPageUID refers to missing BidPages.UID", logged
        )
        self.assertNotIn(text, logged)

    def test_osp_import_rejects_corrupt_embedded_ost_and_cleans_temp_files(self):
        fake_cab = _import_workflow_FakeOspCab(ost_xml="<XML_ROOT>")
        importer = _import_workflow_FakeImporter()
        original_cab = osp_importer_module.ost_cab
        try:
            osp_importer_module.ost_cab = fake_cab
            with self.assertLogs(osp_importer_module.logger, level="ERROR") as logs:
                result = OspImporter(importer).import_osp(
                    "corrupt.osp", "target.mdb", "project-1"
                )
        finally:
            osp_importer_module.ost_cab = original_cab
        self.assertFalse(result)
        self.assertIn("embedded OST data is corrupt", "\n".join(logs.output))
        self.assertEqual(importer.calls, [])
        self.assertFalse(fake_cab.root.exists())


class _NoOstExtractCab(_import_workflow_FakeOspCab):
    """Reports a successful extraction that leaves no files behind."""

    def extract_cab(self, source_path, output_dir):
        self.extract_calls.append(output_dir)
        self.root = Path(self._normal_windows_path(output_dir))
        return True


class _MissingImageExtractCab(_import_workflow_FakeOspCab):
    """Extracts the OST but silently drops every packaged image."""

    def extract_cab(self, source_path, output_dir):
        super().extract_cab(source_path, output_dir)
        for member_path in self.root.rglob("*.pdf"):
            member_path.unlink()
        return True


class _UnreadableListingCab(_import_workflow_FakeOspCab):
    def list_cab(self, _source_path):
        raise _cab_listing_unreadable()


class _ReturningImporter(_import_workflow_FakeImporter):
    def __init__(self, result):
        super().__init__()
        self.result = result

    def import_ost(self, source_path, target_path, project_uid=None):
        super().import_ost(source_path, target_path, project_uid)
        return self.result


def _page_xml(*attributes):
    return "<XML_ROOT><Bid><BidPages><BidPage {}/></BidPages></Bid></XML_ROOT>".format(
        " ".join(f'{name}="{value}"' for name, value in attributes)
    )


class OspImporterFailureAndRollbackTests(unittest.TestCase):
    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def _use_cab(self, fake_cab):
        original = osp_importer_module.ost_cab
        osp_importer_module.ost_cab = fake_cab
        self.addCleanup(setattr, osp_importer_module, "ost_cab", original)

    def _use_working_dir(self, folder):
        patcher = patch.object(
            osp_importer_module, "get_default_working_dir", return_value=folder
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _import(self, importer):
        with self.assertLogs(osp_importer_module.logger, level="WARNING") as logs:
            result = OspImporter(importer).import_osp(
                "source.osp", "target.mdb", "project-1"
            )
        return result, [record.getMessage() for record in logs.records], logs

    def test_import_osp_returns_the_importer_verdict_and_always_cleans_up(self):
        for verdict in (True, False):
            with self.subTest(verdict=verdict):
                fake_cab = _import_workflow_FakeOspCab()
                importer = _ReturningImporter(verdict)
                self._use_cab(fake_cab)
                result = OspImporter(importer).import_osp(
                    "source.osp", "target.mdb", "project-1"
                )
                self.assertIs(result, verdict)
                self.assertEqual(len(importer.calls), 1)
                self.assertFalse(fake_cab.root.exists())

    def test_unreadable_archive_listing_fails_before_any_extraction(self):
        fake_cab = _UnreadableListingCab()
        importer = _import_workflow_FakeImporter()
        self._use_cab(fake_cab)
        with patch.object(osp_importer_module, "_create_extract_temp_dir") as create:
            result, messages, logs = self._import(importer)
        self.assertFalse(result)
        self.assertEqual(
            messages, ["Unexpected OSP import failure: source.osp: OSError"]
        )
        self.assertIsNone(logs.records[0].exc_info)
        create.assert_not_called()
        self.assertEqual(fake_cab.extract_calls, [])
        self.assertEqual(importer.calls, [])

    def test_extraction_failure_message_names_the_archive_and_the_error_type(self):
        fake_cab = _FailingExtractCab()
        self._use_cab(fake_cab)
        result, messages, _logs = self._import(_import_workflow_FakeImporter())
        self.assertFalse(result)
        self.assertEqual(
            messages,
            ["Cannot import OSP source.osp: _OspFormatError"],
        )
        self.assertEqual(
            _extraction_damage(),
            "the OSP archive could not be extracted",
        )

    def test_missing_embedded_ost_after_extraction_fails_and_cleans_up(self):
        fake_cab = _NoOstExtractCab()
        importer = _import_workflow_FakeImporter()
        self._use_cab(fake_cab)
        result, messages, _logs = self._import(importer)
        self.assertFalse(result)
        self.assertEqual(
            messages,
            ["Cannot import OSP source.osp: _OspFormatError"],
        )
        self.assertEqual(
            _extraction_damage(),
            "embedded OST member was not extracted: Project.ost",
        )
        self.assertEqual(importer.calls, [])
        self.assertFalse(fake_cab.root.exists())

    def test_packaged_image_missing_after_extraction_fails_before_the_importer(self):
        member = "TempImages!.tmp\\plan.pdf"
        fake_cab = _MissingImageExtractCab(
            names=["Project.ost", member],
            ost_xml=_page_xml(("ImagePath", "C:\\plans\\plan.pdf")),
        )
        importer = _import_workflow_FakeImporter()
        work = self._folder()
        self._use_cab(fake_cab)
        self._use_working_dir(work)
        result, messages, _logs = self._import(importer)
        self.assertFalse(result)
        self.assertEqual(
            messages,
            ["Cannot import OSP source.osp: _OspFormatError"],
        )
        self.assertEqual(
            _extraction_damage(),
            "image member was not extracted: TempImages!.tmp\\plan.pdf",
        )
        self.assertEqual(importer.calls, [])
        self.assertFalse(fake_cab.root.exists())
        self.assertEqual(list(work.rglob("*.pdf")), [])

    def test_missing_image_member_is_detected_before_any_image_is_copied(self):
        tmp_path = self._folder()
        dest_dir = self._folder() / "dest"
        _import_workflow__write_packaged_image(
            tmp_path, "TempImages!.tmp\\first.pdf", b"first"
        )
        refs = [
            osp_importer_module._ImageReference("a.pdf", "TempImages!.tmp\\first.pdf"),
            osp_importer_module._ImageReference("b.pdf", "TempImages!.tmp\\second.pdf"),
        ]
        with self.assertRaisesRegex(
            osp_importer_module._OspFormatError,
            r"^image member was not extracted: TempImages!\.tmp\\second\.pdf$",
        ):
            OspImporter(_import_workflow_FakeImporter())._copy_referenced_images(
                tmp_path, dest_dir, refs
            )
        self.assertFalse(dest_dir.exists())

    def test_a_copy_failure_leaves_the_ost_untouched_and_skips_the_import(self):
        names = [
            "Project.ost",
            "TempImages!.tmp\\one.pdf",
            "TempImages!.tmp\\two.pdf",
        ]
        xml = _page_xml(
            ("ImagePath", "C:\\plans\\one.pdf"),
            ("OverlayImagePath", "C:\\plans\\two.pdf"),
        )
        fake_cab = _import_workflow_FakeOspCab(names=names, ost_xml=xml)
        importer = _StagedOstRecorder()
        work = self._folder()
        self._use_cab(fake_cab)
        self._use_working_dir(work)
        real_copy = osp_importer_module.shutil.copy2
        copied = []

        def flaky_copy(source, destination):
            if copied:
                raise _disk_full()
            copied.append(destination)
            return real_copy(source, destination)

        with patch.object(osp_importer_module.shutil, "copy2", flaky_copy):
            result, messages, logs = self._import(importer)
        self.assertFalse(result)
        self.assertEqual(
            messages, ["Unexpected OSP import failure: source.osp: OSError"]
        )
        self.assertIsNone(logs.records[0].exc_info)
        self.assertEqual(len(copied), 1)
        self.assertEqual(importer.calls, [])
        self.assertFalse(fake_cab.root.exists())

    def test_a_copy_failure_does_not_rewrite_the_embedded_ost(self):
        tmp_path = self._folder()
        member_one = "TempImages!.tmp\\one.pdf"
        member_two = "TempImages!.tmp\\two.pdf"
        _import_workflow__write_packaged_image(tmp_path, member_one, b"one")
        _import_workflow__write_packaged_image(tmp_path, member_two, b"two")
        ost_path = tmp_path / "Project.ost"
        original = _page_xml(
            ("ImagePath", "C:\\plans\\one.pdf"),
            ("OverlayImagePath", "C:\\plans\\two.pdf"),
        )
        ost_path.write_text(original, encoding="utf-8")
        calls = []

        def flaky_copy(source, destination):
            calls.append(destination)
            if len(calls) == _FAILING_COPY_CALL:
                raise _disk_full()

        with (
            patch.object(osp_importer_module.shutil, "copy2", flaky_copy),
            self.assertRaisesRegex(OSError, "^disk full$"),
        ):
            OspImporter(_import_workflow_FakeImporter())._extract_images(
                tmp_path,
                ost_path,
                tmp_path / "dest",
                _image_members(member_one, member_two),
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(ost_path.read_text(encoding="utf-8"), original)

    def test_one_packaged_member_referenced_twice_is_copied_once_for_both_paths(self):
        tmp_path = self._folder()
        member = "TempImages!.tmp\\plan.pdf"
        _import_workflow__write_packaged_image(tmp_path, member, b"plan")
        ost_path = tmp_path / "Project.ost"
        ost_path.write_text(
            _page_xml(
                ("ImagePath", "C:\\plans\\plan.pdf"),
                ("OverlayImagePath", "D:\\other\\plan.pdf"),
            ),
            encoding="utf-8",
        )
        dest_dir = tmp_path / "dest"
        real_copy = osp_importer_module.shutil.copy2
        with patch.object(
            osp_importer_module.shutil, "copy2", side_effect=real_copy
        ) as copy:
            OspImporter(_import_workflow_FakeImporter())._extract_images(
                tmp_path, ost_path, dest_dir, _image_members(member)
            )
        self.assertEqual(copy.call_count, 1)
        page = parse_xml_file(ost_path).getroot().find(".//BidPage")
        self.assertEqual(page.get("ImagePath"), str(dest_dir / "plan.pdf"))
        self.assertEqual(page.get("OverlayImagePath"), str(dest_dir / "plan.pdf"))
        self.assertEqual([path.name for path in dest_dir.iterdir()], ["plan.pdf"])

    def test_distinct_members_sharing_a_staging_name_are_never_merged(self):
        first = "TempImages!.tmp\\a.pdf"
        second = "TempImages!.tmp\\b.pdf"
        for same_content in (True, False):
            with self.subTest(same_content=same_content):
                tmp_path = self._folder()
                dest_dir = tmp_path / "dest"
                _import_workflow__write_packaged_image(tmp_path, first, b"alpha")
                _import_workflow__write_packaged_image(
                    tmp_path, second, b"alpha" if same_content else b"bravo"
                )
                refs = [
                    osp_importer_module._ImageReference("a.pdf", first),
                    osp_importer_module._ImageReference("b.pdf", second),
                ]
                importer = OspImporter(_import_workflow_FakeImporter())
                with patch.object(
                    osp_importer_module,
                    "_image_destination_relative_path",
                    return_value=Path("shared.pdf"),
                ):
                    if same_content:
                        with self.assertRaisesRegex(
                            osp_importer_module._OspFormatError,
                            r"^image staging destination collision between "
                            r"'TempImages!\.tmp\\\\b\.pdf' and "
                            r"'tempimages!\.tmp\\\\a\.pdf'$",
                        ):
                            importer._copy_referenced_images(tmp_path, dest_dir, refs)
                    else:
                        copied = importer._copy_referenced_images(
                            tmp_path, dest_dir, refs
                        )
                        digest = hashlib.sha256(b"bravo").hexdigest()[:16]
                        self.assertEqual(
                            copied,
                            {
                                "a.pdf": str(dest_dir / "shared.pdf"),
                                "b.pdf": str(dest_dir / f"shared-{digest}.pdf"),
                            },
                        )
                        self.assertEqual(
                            (dest_dir / "shared.pdf").read_bytes(), b"alpha"
                        )
                        self.assertEqual(
                            (dest_dir / f"shared-{digest}.pdf").read_bytes(), b"bravo"
                        )

    def test_image_reference_collection_checks_each_attribute_independently(self):
        members = _image_members(
            "TempImages!.tmp\\over.pdf", "TempImages!.tmp\\img.pdf"
        )
        collect = OspImporter(_import_workflow_FakeImporter())._collect_image_references
        resolved_overlay = parse_xml_text(
            _page_xml(("ImagePath", ""), ("OverlayImagePath", "C:\\x\\over.pdf"))
        )
        refs = collect(resolved_overlay, members)
        self.assertEqual(
            [(ref.original_path, ref.member_name) for ref in refs],
            [("C:\\x\\over.pdf", "TempImages!.tmp\\over.pdf")],
        )
        unsupported_first = parse_xml_text(
            _page_xml(
                ("ImagePath", "C:\\x\\notes.txt"),
                ("OverlayImagePath", "C:\\x\\over.pdf"),
            )
        )
        with self.assertNoLogs(osp_importer_module.logger, level="WARNING"):
            refs = collect(unsupported_first, members)
        self.assertEqual([ref.original_path for ref in refs], ["C:\\x\\over.pdf"])
        missing_first = parse_xml_text(
            _page_xml(
                ("ImagePath", "C:\\x\\gone.pdf"),
                ("OverlayImagePath", "C:\\x\\over.pdf"),
            )
        )
        with self.assertLogs(osp_importer_module.logger, level="WARNING") as logs:
            refs = collect(missing_first, members)
        self.assertEqual([ref.original_path for ref in refs], ["C:\\x\\over.pdf"])
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "OSP import could not resolve 1 referenced image(s) in the package. "
                    "Import will continue and preserve those original paths."
                )
            ],
        )

    def test_the_log_counts_each_missing_image_once_without_its_path(self):
        importer = OspImporter(_import_workflow_FakeImporter())
        root = parse_xml_text(
            _page_xml(
                ("ImagePath", "C:\\Customer Smith\\gone.pdf"),
                ("OverlayImagePath", "C:\\Customer Smith\\lost.pdf"),
            )
        )
        root.append(root.find(".//BidPage"))
        with self.assertLogs(osp_importer_module.logger, level="WARNING") as logs:
            self.assertEqual(importer._collect_image_references(root, {}), [])
        (record,) = logs.records
        self.assertIn("could not resolve 2 referenced image(s)", record.getMessage())
        self.assertNotIn("Smith", record.getMessage())

    def test_extraction_directory_is_a_prefixed_fresh_folder_under_the_system_temp(
        self,
    ):
        folder = self._folder()
        with patch.object(
            osp_importer_module.tempfile, "gettempdir", return_value=str(folder)
        ):
            created = osp_importer_module._create_extract_temp_dir(("plan.ost",))
        self.addCleanup(osp_importer_module._remove_temp_tree, created)
        self.assertTrue(created.is_dir())
        self.assertEqual(created.parent, folder)
        self.assertRegex(created.name, r"^ostv_osp_[a-z0-9_]{8}$")
        self.assertEqual(list(created.iterdir()), [])

    def test_package_inspection_normalizes_member_names_and_indexes_images(self):
        package = osp_importer_module._inspect_package(
            [
                "Plan.OST",
                "TempImages!.tmp/Sub/Sheet.PDF",
                "notes\\readme.txt",
                "Other.tif",
            ]
        )
        self.assertEqual(
            package.member_names,
            (
                "Plan.OST",
                "TempImages!.tmp\\Sub\\Sheet.PDF",
                "notes\\readme.txt",
                "Other.tif",
            ),
        )
        self.assertEqual(package.ost_member_name, "Plan.OST")
        self.assertEqual(
            package.image_members_by_path,
            {"tempimages!.tmp\\sub\\sheet.pdf": "TempImages!.tmp\\Sub\\Sheet.PDF"},
        )
        for field, value in (
            ("ost_member_name", "x.ost"),
            ("member_names", ()),
        ):
            with (
                self.subTest(field=field),
                self.assertRaises(dataclasses.FrozenInstanceError),
            ):
                setattr(package, field, value)
        reference = osp_importer_module._ImageReference(
            "a.pdf", "TempImages!.tmp\\a.pdf"
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            reference.member_name = "other"

    def test_cab_member_name_safety_rules_return_exact_booleans(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for unsafe in (
            None,
            5,
            "",
            "/abs.png",
            "\\abs.png",
            "C:\\x.png",
            "C:x.png",
            "..\\x",
            "../x",
            "ok/../x.pdf",
            "ok\\..\\x.pdf",
            "a.ost:stream",
            ".",
            "\\\\server\\share\\x.pdf",
        ):
            with self.subTest(unsafe=unsafe):
                self.assertIs(safe(unsafe), False)
        for allowed in (
            "Project.ost",
            "TempImages!.tmp\\sheet.pdf",
            "TempImages!.tmp/sheet.pdf",
            "ok/./file.pdf",
            "name with spaces.pdf",
        ):
            with self.subTest(allowed=allowed):
                self.assertIs(safe(allowed), True)
        self.assertEqual(
            osp_importer_module._windows_path_parts("a/./b\\c"), ("a", "b", "c")
        )

    def test_supported_image_paths_depend_on_the_final_component_suffix(self):
        supported = osp_importer_module._is_supported_image_path
        for path, expected in (
            ("C:\\plans\\a.pdf", True),
            ("C:/plans/a.PDF", True),
            ("a.tif", True),
            ("a.TIFF", True),
            ("a.png", False),
            ("a", False),
            ("C:\\plans\\.pdf", False),
            ("C:/plans/.pdf", False),
            ("dir.pdf\\a", False),
            ("dir.pdf/a", False),
        ):
            with self.subTest(path=path):
                self.assertIs(supported(path), expected)

    def test_windows_path_limit_boundary_is_exclusive_at_240_characters(self):
        root = Path("C:\\t")
        safe = osp_importer_module._is_safe_extract_root
        at_limit = "m" * (240 - len(str(root)) - 1)
        self.assertEqual(len(str(root / at_limit)), 240)
        under_limit = at_limit[:-1]
        self.assertEqual(len(str(root / under_limit)), 239)
        with patch.object(osp_importer_module.os, "name", "nt"):
            self.assertIs(safe(root, (under_limit,)), True)
            self.assertIs(safe(root, (at_limit,)), False)
            self.assertIs(safe(root, ()), True)

    def test_value_comparisons_return_exact_booleans(self):
        folder = self._folder()
        base = folder / "base.bin"
        base.write_bytes(b"abcdef")
        for name, content, expected in (
            ("same.bin", b"abcdef", True),
            ("other_size.bin", b"abcde", False),
            ("other_bytes.bin", b"abcdeX", False),
        ):
            with self.subTest(name=name):
                other = folder / name
                other.write_bytes(content)
                self.assertIs(
                    osp_importer_module._files_have_same_content(base, other), expected
                )


class OspImporterRealArchiveTests(unittest.TestCase):
    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def _write_osp(self, folder, members):
        sources, names = [], []
        for index, (name, content) in enumerate(members.items()):
            source = folder / f"source-{index}.bin"
            source.write_bytes(
                content if isinstance(content, bytes) else content.encode("utf-8")
            )
            sources.append(str(source))
            names.append(name)
        archive = folder / "package.osp"
        self.assertTrue(
            osp_importer_module.ost_cab.create_cab_with_names(
                sources, names, str(archive)
            )
        )
        return archive

    def test_garbage_empty_and_missing_archives_are_rejected_as_having_no_ost(self):
        folder = self._folder()
        garbage = folder / "garbage.osp"
        garbage.write_bytes(b"this is not a cabinet file" * 8)
        empty = folder / "empty.osp"
        empty.write_bytes(b"")
        missing = folder / "missing.osp"
        for label, archive in (
            ("garbage", garbage),
            ("empty", empty),
            ("missing", missing),
        ):
            with self.subTest(archive=label):
                importer = _import_workflow_FakeImporter()
                with self.assertLogs(osp_importer_module.logger, level="ERROR") as logs:
                    result = OspImporter(importer).import_osp(
                        str(archive), "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    [f"Cannot import OSP {archive}: _OspFormatError"],
                )
                self.assertEqual(
                    _refusal(osp_importer_module.ost_cab.list_cab(str(archive))),
                    "archive must contain exactly one top-level .ost file; found 0",
                )
                self.assertEqual(importer.calls, [])

    def test_a_takeoff_of_a_condition_without_a_bid_refuses_a_real_archive(self):
        archive = self._write_osp(
            self._folder(),
            {
                "Project.ost": """
                <XML_ROOT><Bid UID="1">
                  <BidConditions><BidCondition UID="10" Name="Slab"/></BidConditions>
                  <BidPages><BidPage UID="20" BidUID="1"><BidTakeoffs>
                    <BidTakeoff UID="30" BidUID="1" BidPageUID="20"
                                BidConditionUID="10"/>
                  </BidTakeoffs></BidPage></BidPages>
                </Bid></XML_ROOT>
                """
            },
        )
        writes = []
        importer = OspImporter(
            OstImporter(SimpleNamespace(import_ost_data=lambda *a: writes.append(a)))
        )
        with self.assertLogs(level="ERROR"):
            result = importer.import_osp(str(archive), "target.mdb")
        with self.assertRaises(ValueError) as queued:
            importer.import_osp_mutation(str(archive), "database", None, None)
        self.assertFalse(result)
        self.assertIn('the condition "Slab"', result.message)
        self.assertEqual(str(queued.exception), result.message)
        self.assertEqual(writes, [])

    def test_a_row_that_needs_a_row_without_a_bid_refuses_a_real_archive(self):
        source = """
            <XML_ROOT><Bid UID="1">
              <BidConditions>
                <BidCondition UID="10" BidUID="1" Name="Slab"/>
              </BidConditions>
              <BidAreas>
                <BidArea UID="40" BidUID="{area}" Name="Floor 1"/>
                <BidArea UID="41" BidUID="1" ParentUID="40"/>
              </BidAreas>
              <BidPages><BidPage UID="20" BidUID="{page}" Name="A-101"><BidTakeoffs>
                <BidTakeoff UID="30" BidUID="{takeoff}" BidPageUID="20"
                            BidConditionUID="10"/>
                <BidTakeoff UID="31" BidUID="1" BidPageUID="20"
                            BidConditionUID="10" ParentUID="30"/>
              </BidTakeoffs></BidPage></BidPages>
            </Bid></XML_ROOT>
            """
        for hidden, named in (
            ("page", 'a takeoff on the page "A-101"'),
            ("takeoff", 'a takeoff of the condition "Slab" on the page "A-101"'),
            ("area", 'the area "Floor 1"'),
        ):
            with self.subTest(hidden):
                owners = {"page": "1", "takeoff": "1", "area": "1", hidden: "0"}
                archive = self._write_osp(
                    self._folder(), {"Project.ost": source.format(**owners)}
                )
                writes = []
                writer = SimpleNamespace(
                    import_ost_data=lambda *a, writes=writes: writes.append(a)
                )
                importer = OspImporter(OstImporter(writer))
                with self.assertLogs(level="ERROR"):
                    result = importer.import_osp(str(archive), "target.mdb")
                with self.assertRaises(ValueError) as queued:
                    importer.import_osp_mutation(str(archive), "database", None, None)
                self.assertFalse(result)
                self.assertIn(named, result.message)
                self.assertEqual(str(queued.exception), result.message)
                self.assertEqual(writes, [])

    def test_real_archive_with_a_traversal_member_is_rejected_before_extraction(self):
        folder = self._folder()
        probe = "ostv_traversal_probe.pdf"
        archive = self._write_osp(
            folder, {"Project.ost": "<XML_ROOT />", f"..\\{probe}": b"payload"}
        )
        importer = _import_workflow_FakeImporter()
        with (
            patch.object(osp_importer_module, "_create_extract_temp_dir") as create,
            self.assertLogs(osp_importer_module.logger, level="ERROR") as logs,
        ):
            result = OspImporter(importer).import_osp(
                str(archive), "target.mdb", "project-1"
            )
        self.assertFalse(result)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [f"Cannot import OSP {archive}: _OspFormatError"],
        )
        self.assertEqual(
            _refusal(osp_importer_module.ost_cab.list_cab(str(archive))),
            f"unsafe CAB member path: '..\\\\{probe}'",
        )
        create.assert_not_called()
        self.assertEqual(importer.calls, [])
        self.assertFalse((Path(tempfile.gettempdir()) / probe).exists())

    def test_real_archives_with_members_outside_the_extraction_write_nothing(self):
        # The native extractor writes absolute, rooted and ``..`` member names
        # for real: every hostile name here points into this test's own folder.
        for label in (
            "absolute",
            "rooted",
            "relative",
            "relative with forward slashes",
        ):
            with self.subTest(form=label):
                folder = self._folder()
                extract_root = folder / "extract"
                extract_root.mkdir()
                outside = folder / "outside"
                outside.mkdir()
                name = _import_workflow_hostile_cab_member_names(outside, extract_root)[
                    label
                ]
                archive = self._write_osp(
                    folder, {"Project.ost": "<XML_ROOT />", name: b"payload"}
                )
                importer = _import_workflow_FakeImporter()
                with (
                    patch.object(
                        osp_importer_module,
                        "_create_extract_temp_dir",
                        return_value=extract_root,
                    ) as create,
                    self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        str(archive), "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    [f"Cannot import OSP {archive}: _OspFormatError"],
                )
                self.assertEqual(
                    _refusal(osp_importer_module.ost_cab.list_cab(str(archive))),
                    f"unsafe CAB member path: {name!r}",
                )
                create.assert_not_called()
                self.assertEqual(importer.calls, [])
                self.assertEqual(list(outside.iterdir()), [])
                self.assertEqual(list(extract_root.iterdir()), [])

    def test_the_drawings_of_any_bid_name_go_into_a_folder_of_their_own(self):
        for name, folder_name in (
            ("..", "Bid"),
            (".", "Bid"),
            ("...", "Bid"),
            (". .", "Bid"),
            (".. ", "Bid"),
            ("Plan.", "Plan"),
            ("Plan ", "Plan"),
            ("Plan. .", "Plan"),
            ("..Plan", "..Plan"),
            ("Plan.v2", "Plan.v2"),
        ):
            with self.subTest(name=name):
                folder = self._folder()
                work = folder / "home" / "work"
                work.mkdir(parents=True)
                archive = self._write_osp(
                    folder,
                    {
                        f"{name}.ost": _page_xml(("ImagePath", "plan.pdf")),
                        "TempImages!.tmp\\plan.pdf": b"%PDF packaged drawing",
                    },
                )
                importer = _StagedOstRecorder()
                with patch.object(
                    osp_importer_module, "get_default_working_dir", return_value=work
                ):
                    result = OspImporter(importer).import_osp(
                        str(archive), "target.mdb", "project-1"
                    )
                self.assertIs(result, True)
                written = [p for p in (folder / "home").rglob("*") if p.is_file()]
                self.assertEqual(written, [work / folder_name / "plan.pdf"])
                self.assertEqual(
                    parse_xml_text(importer.staged[0][2])
                    .find(".//BidPage")
                    .get("ImagePath"),
                    str(written[0]),
                )

    def test_real_archive_stages_images_rewrites_paths_and_removes_the_extraction(self):
        folder = self._folder()
        work = folder / "work"
        xml = _page_xml(("ImagePath", "C:\\plans\\plan.pdf"))
        archive = self._write_osp(
            folder,
            {
                "Project.ost": xml,
                "TempImages!.tmp\\plan.pdf": b"%PDF packaged drawing",
            },
        )
        importer = _StagedOstRecorder()
        with patch.object(
            osp_importer_module, "get_default_working_dir", return_value=work
        ):
            result = OspImporter(importer).import_osp(
                str(archive), "target.mdb", "project-1"
            )
        self.assertIs(result, True)
        staged_path, staged_existed, staged_text = importer.staged[0]
        self.assertIs(staged_existed, True)
        self.assertEqual(staged_path.name, "Project.ost")
        staged_image = work / "Project" / "plan.pdf"
        self.assertEqual(staged_image.read_bytes(), b"%PDF packaged drawing")
        self.assertEqual(
            parse_xml_text(staged_text).find(".//BidPage").get("ImagePath"),
            str(staged_image),
        )
        self.assertFalse(staged_path.parent.exists())
        self.assertEqual([path.name for path in work.iterdir()], ["Project"])


class OspImporterSecondPassTests(unittest.TestCase):
    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def _use_cab(self, fake_cab):
        original = osp_importer_module.ost_cab
        osp_importer_module.ost_cab = fake_cab
        self.addCleanup(setattr, osp_importer_module, "ost_cab", original)

    def test_the_extraction_folder_is_a_fresh_prefixed_folder_in_the_chosen_parent(
        self,
    ):
        parent = self._folder() / "missing" / "parent"
        with patch.object(
            osp_importer_module.tempfile, "gettempdir", return_value=str(parent)
        ):
            first = osp_importer_module._create_extract_temp_dir(("plan.ost",))
            second = osp_importer_module._create_extract_temp_dir(("plan.ost",))
        self.assertEqual((first.parent, second.parent), (parent, parent))
        self.assertNotEqual(first, second)
        for created in (first, second):
            self.assertTrue(created.name.startswith("ostv_osp_"), created.name)
            self.assertGreater(len(created.name), len("ostv_osp_"))
            self.assertEqual(list(created.iterdir()), [])

    def test_import_osp_forwards_the_target_and_the_project_uid(self):
        for arguments, expected in (
            (("source.osp", "target.mdb", "project-1"), ("target.mdb", "project-1")),
            (("source.osp", "target.mdb"), ("target.mdb", None)),
        ):
            with self.subTest(arguments=arguments):
                fake_cab = _import_workflow_FakeOspCab()
                importer = _StagedOstRecorder()
                self._use_cab(fake_cab)
                self.assertIs(OspImporter(importer).import_osp(*arguments), True)
                self.assertEqual(len(importer.calls), 1)
                self.assertEqual(importer.calls[0][0], "ost")
                self.assertEqual(importer.calls[0][2:], expected)

    def test_path_normalisation_replaces_only_separators(self):
        safe = osp_importer_module._is_safe_cab_member_name
        self.assertIs(safe("..X/a.pdf"), True)
        self.assertIs(safe("a/..X/b.pdf"), True)
        self.assertIs(safe("\\\\server\\share"), False)
        self.assertEqual(
            osp_importer_module._windows_path_parts("a/MAX/b"), ("a", "MAX", "b")
        )
        supported = osp_importer_module._is_supported_image_path
        self.assertIs(supported("C:\\plans\\a.pdfX/"), False)
        self.assertIs(supported("C:\\plans\\a.pdf/"), True)

    def test_interrupts_are_never_swallowed_by_cleanup_or_import(self):
        folder = self._folder()
        with (
            patch.object(
                osp_importer_module.shutil, "rmtree", side_effect=KeyboardInterrupt
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            osp_importer_module._remove_temp_tree(folder)

        class InterruptedImporter(_import_workflow_FakeImporter):
            def import_ost(self, source_path, target_path, project_uid=None):
                raise KeyboardInterrupt

        fake_cab = _import_workflow_FakeOspCab()
        self._use_cab(fake_cab)
        with self.assertRaises(KeyboardInterrupt):
            OspImporter(InterruptedImporter()).import_osp(
                "source.osp", "target.mdb", "project-1"
            )
        self.assertFalse(fake_cab.root.exists())

    def test_failed_temp_folder_removal_message_names_the_folder(self):
        folder = self._folder()
        with (
            patch.object(
                osp_importer_module.shutil,
                "rmtree",
                side_effect=PermissionError("locked"),
            ),
            self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
        ):
            osp_importer_module._remove_temp_tree(folder)
        self.assertEqual(
            [(record.levelno, record.getMessage()) for record in logs.records],
            [
                (
                    osp_importer_module.logging.WARNING,
                    (
                        "Failed to remove temporary OSP extraction directory "
                        f"{folder}: PermissionError"
                    ),
                )
            ],
        )

    def test_package_rejections_use_exact_messages(self):
        inspect = osp_importer_module._inspect_package
        duplicate = "tempimages!.TMP\\SHEET.PDF"
        with self.assertRaises(osp_importer_module._OspFormatError) as caught:
            inspect(["Project.ost", "TempImages!.tmp\\sheet.pdf", duplicate])
        self.assertEqual(
            str(caught.exception), f"duplicate or conflicting CAB member: {duplicate!r}"
        )
        unsupported = "TempImages!.tmp\\notes.txt"
        with self.assertRaises(osp_importer_module._OspFormatError) as caught:
            inspect(["Project.ost", unsupported])
        self.assertEqual(
            str(caught.exception),
            f"unsupported member under TempImages!.tmp: {unsupported!r}",
        )

    def test_image_staging_content_address_collision_message(self):
        resolve = osp_importer_module._non_conflicting_image_destination
        root = self._folder()
        source = root / "source.png"
        source.write_bytes(b"new image")
        digest = hashlib.sha256(b"new image").hexdigest()
        destination = root / "plan.png"
        destination.write_bytes(b"old")
        for length in (16, 32, len(digest)):
            (root / f"plan-{digest[:length]}.png").write_bytes(b"other")
        with self.assertRaises(osp_importer_module._OspFormatError) as caught:
            resolve(source, destination)
        self.assertEqual(
            str(caught.exception),
            "image staging content-address collision for 'plan.png'",
        )

    def test_corrupt_embedded_ost_message_names_archive_and_error_type(self):
        fake_cab = _import_workflow_FakeOspCab(ost_xml="<XML_ROOT>")
        self._use_cab(fake_cab)
        with self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs:
            result = OspImporter(_import_workflow_FakeImporter()).import_osp(
                "corrupt.osp", "target.mdb", "project-1"
            )
        self.assertFalse(result)
        self.assertEqual(
            [record.levelno for record in logs.records],
            [osp_importer_module.logging.ERROR],
        )
        self.assertIsNone(logs.records[0].exc_info)
        self.assertEqual(
            logs.records[0].getMessage(),
            "Cannot import OSP corrupt.osp: embedded OST data is corrupt: ParseError",
        )

    def test_explicit_package_root_references_never_fall_back_to_a_flat_basename(
        self,
    ):
        members = _image_members("TempImages!.tmp\\b.pdf")
        resolve = osp_importer_module._resolve_image_member
        self.assertEqual(
            resolve("TempImages!.tmp\\b.pdf", members), "TempImages!.tmp\\b.pdf"
        )
        self.assertIsNone(resolve("TempImages!.tmp\\other\\b.pdf", members))
        self.assertIsNone(resolve("tempimages!.TMP\\deep\\er\\b.pdf", members))

    def test_rewritten_ost_keeps_non_ascii_text_literally_without_a_declaration(self):
        tmp_path = self._folder()
        member = "TempImages!.tmp\\plan.pdf"
        _import_workflow__write_packaged_image(tmp_path, member, b"plan")
        ost_path = tmp_path / "Project.ost"
        ost_path.write_text(
            _page_xml(
                ("Name", "Caf\u00e9 \u4e2d"), ("ImagePath", "C:\\plans\\plan.pdf")
            ),
            encoding="utf-8",
        )
        dest_dir = tmp_path / "dest"
        OspImporter(_import_workflow_FakeImporter())._extract_images(
            tmp_path, ost_path, dest_dir, _image_members(member)
        )
        text = ost_path.read_bytes().decode("utf-8")
        self.assertIn("Caf\u00e9 \u4e2d", text)
        self.assertNotIn("&#", text)
        self.assertTrue(text.startswith("<XML_ROOT>"))
        self.assertIn(str(dest_dir / "plan.pdf"), text)


class _TypeRecordingImporter(_import_workflow_FakeImporter):
    def __init__(self):
        super().__init__()
        self.source_types = []

    def import_ost(self, source_path, target_path, project_uid=None):
        self.source_types.append(type(source_path))
        return super().import_ost(source_path, target_path, project_uid)

    def import_ost_mutation(self, source_path, target_path, project_uid, recorder):
        self.source_types.append(type(source_path))
        return super().import_ost_mutation(
            source_path, target_path, project_uid, recorder
        )


class _DirectoryOstExtractCab(_import_workflow_FakeOspCab):
    """Extracts a directory where the embedded OST file should be."""

    def extract_cab(self, source_path, output_dir):
        self.extract_calls.append(output_dir)
        self.root = Path(self._normal_windows_path(output_dir))
        (self.root / "Project.ost").mkdir()
        return True


class OspImporterSecondPassContractTests(unittest.TestCase):
    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def _use_cab(self, fake_cab):
        original = osp_importer_module.ost_cab
        osp_importer_module.ost_cab = fake_cab
        self.addCleanup(setattr, osp_importer_module, "ost_cab", original)

    def test_import_without_a_project_uid_passes_none_and_a_text_path(self):
        fake_cab = _import_workflow_FakeOspCab()
        importer = _TypeRecordingImporter()
        self._use_cab(fake_cab)
        self.assertIs(OspImporter(importer).import_osp("s.osp", "t.mdb"), True)
        self.assertEqual(importer.calls[0][2:], ("t.mdb", None))
        self.assertEqual(
            OspImporter(importer).import_osp_mutation("s.osp", "t.sql", None, None),
            {"bid_uids": {"source": "target"}},
        )
        self.assertEqual(importer.calls[1][2:], ("t.sql", None, None))
        self.assertEqual(importer.source_types, [str, str])

    def test_expected_import_failures_log_errors_without_tracebacks(self):
        for label, fake_cab, expected in (
            (
                "format",
                _import_workflow_FakeOspCab(names=["First.ost", "Second.ost"]),
                "Cannot import OSP s.osp: _OspFormatError",
            ),
            ("extraction", _FailingExtractCab(), None),
        ):
            with self.subTest(case=label):
                self._use_cab(fake_cab)
                with self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs:
                    result = OspImporter(_import_workflow_FakeImporter()).import_osp(
                        "s.osp", "t.mdb", "p"
                    )
                self.assertFalse(result)
                self.assertEqual(len(logs.records), 1)
                self.assertEqual(
                    logs.records[0].levelno, osp_importer_module.logging.ERROR
                )
                self.assertIsNone(logs.records[0].exc_info)
                if expected is not None:
                    self.assertEqual(logs.records[0].getMessage(), expected)

    def test_unresolved_image_warning_is_a_warning_and_the_result_is_a_list(self):
        members = _image_members("TempImages!.tmp\\over.pdf")
        collect = OspImporter(_import_workflow_FakeImporter())._collect_image_references
        root = parse_xml_text(
            _page_xml(
                ("ImagePath", "C:\\x\\gone.pdf"),
                ("OverlayImagePath", "C:\\x\\over.pdf"),
            )
        )
        with self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs:
            refs = collect(root, members)
        self.assertEqual(
            [record.levelno for record in logs.records],
            [osp_importer_module.logging.WARNING],
        )
        self.assertIs(type(refs), list)
        self.assertEqual(len(refs), 1)

    def test_casefold_semantics_are_used_for_member_matching_and_staging_keys(self):
        inspect = osp_importer_module._inspect_package
        with self.assertRaisesRegex(
            osp_importer_module._OspFormatError,
            "^duplicate or conflicting CAB member: ",
        ):
            inspect(
                [
                    "Project.ost",
                    "TempImages!.tmp\\Stra\u00dfe.pdf",
                    "TempImages!.tmp\\STRASSE.pdf",
                ]
            )
        long_s_root = "TempImage\u017f!.tmp\\notes.txt"
        with self.assertRaisesRegex(
            osp_importer_module._OspFormatError,
            "^unsupported member under TempImages!.tmp: ",
        ):
            inspect(["Project.ost", long_s_root])
        resolve = osp_importer_module._resolve_image_member
        upper = "TempImages!.tmp\\STRASSE.pdf"
        sharp = "TempImages!.tmp\\Stra\u00dfe.pdf"
        self.assertEqual(
            resolve("C:\\x\\Stra\u00dfe.pdf", _image_members(upper)), upper
        )
        self.assertEqual(resolve("C:\\x\\STRASSE.pdf", _image_members(sharp)), sharp)
        deep = "TempImages!.tmp\\Sub\\Stra\u00dfe.pdf"
        digest = hashlib.sha1(
            deep.casefold().encode("utf-8"), usedforsecurity=False
        ).hexdigest()[:16]
        self.assertEqual(
            osp_importer_module._image_destination_relative_path(deep),
            Path("Images") / digest / "Stra\u00dfe.pdf",
        )

    def test_staging_destinations_that_differ_only_by_case_are_a_collision(self):
        first = "TempImages!.tmp\\a.pdf"
        second = "TempImages!.tmp\\b.pdf"
        for names in (("Shared.pdf", "shared.pdf"), ("Stra\u00dfe.pdf", "STRASSE.pdf")):
            with self.subTest(names=names):
                tmp_path = self._folder()
                _import_workflow__write_packaged_image(tmp_path, first, b"alpha")
                _import_workflow__write_packaged_image(tmp_path, second, b"alpha")
                refs = [
                    osp_importer_module._ImageReference("a.pdf", first),
                    osp_importer_module._ImageReference("b.pdf", second),
                ]
                with (
                    patch.object(
                        osp_importer_module,
                        "_image_destination_relative_path",
                        side_effect=[Path(names[0]), Path(names[1])],
                    ),
                    self.assertRaisesRegex(
                        osp_importer_module._OspFormatError,
                        "^image staging destination collision between ",
                    ),
                ):
                    OspImporter(
                        _import_workflow_FakeImporter()
                    )._copy_referenced_images(tmp_path, tmp_path / "dest", refs)

    def test_a_directory_in_place_of_the_extracted_ost_is_a_format_error(self):
        fake_cab = _DirectoryOstExtractCab()
        importer = _import_workflow_FakeImporter()
        self._use_cab(fake_cab)
        with self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs:
            result = OspImporter(importer).import_osp("source.osp", "t.mdb", "p")
        self.assertFalse(result)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["Cannot import OSP source.osp: _OspFormatError"],
        )
        self.assertEqual(
            _extraction_damage(), "embedded OST member was not extracted: Project.ost"
        )
        self.assertEqual(importer.calls, [])
        self.assertFalse(fake_cab.root.exists())

    def test_a_directory_in_place_of_a_packaged_image_is_not_extracted(self):
        tmp_path = self._folder()
        (tmp_path / "TempImages!.tmp" / "plan.pdf").mkdir(parents=True)
        dest_dir = tmp_path / "dest"
        refs = [
            osp_importer_module._ImageReference("a.pdf", "TempImages!.tmp\\plan.pdf")
        ]
        with self.assertRaisesRegex(
            osp_importer_module._OspFormatError,
            r"^image member was not extracted: TempImages!\.tmp\\plan\.pdf$",
        ):
            OspImporter(_import_workflow_FakeImporter())._copy_referenced_images(
                tmp_path, dest_dir, refs
            )
        self.assertFalse(dest_dir.exists())

    def test_staging_names_taken_by_directories_are_never_reused(self):
        resolve = osp_importer_module._non_conflicting_image_destination
        root = self._folder()
        source = root / "source.png"
        source.write_bytes(b"new image")
        digest = hashlib.sha256(b"new image").hexdigest()
        destination = root / "plan.png"
        destination.mkdir()
        self.assertEqual(resolve(source, destination), root / f"plan-{digest[:16]}.png")
        (root / f"plan-{digest[:16]}.png").mkdir()
        self.assertEqual(resolve(source, destination), root / f"plan-{digest[:32]}.png")


_RESERVED_DEVICE_MEMBER_NAMES = (
    "nul",
    "NUL.ost",
    "con.pdf",
    "COM1",
    "aux.ost",
    "Lpt9.txt",
    "prn",
    "PRN.OST",
    "com9.pdf",
    "lpt1",
    "nul.",
    "nul..",
    "nul .txt",
    "nul . .txt",
    "NUL.tar.gz",
    "con.d.pdf",
    "CONIN$",
    "conout$.txt",
    "COM\u00b9.pdf",
    "lpt\u00b3",
    "docs\\aux",
    "docs\\nul\\readme.pdf",
    "docs/con/readme.pdf",
    "nul\\readme.pdf",
    "TempImages!.tmp\\COM3.pdf",
    "TempImages!.tmp\\sub\\aux.pdf",
    "TempImages!.tmp\\nul\\plan.pdf",
    "TempImages!.tmp/Lpt2.tif",
)
_DRIVE_WITHOUT_ROOT_MEMBER_NAMES = (
    "//?/",
    "\\\\?\\",
    "/\\?/",
    "\\/?\\",
    "//?\\",
    "//./",
    "\\\\.\\",
    "//?/C:/x",
    "\\\\?\\C:\\x.pdf",
    "\\\\?\\UNC\\server\\share",
    "//server/share/x",
    "//server/share",
)


class OspImporterReservedAndDeviceNameTests(unittest.TestCase):
    """Windows device names and extended-length prefixes are never extracted."""

    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def _use_cab(self, fake_cab):
        original = osp_importer_module.ost_cab
        osp_importer_module.ost_cab = fake_cab
        self.addCleanup(setattr, osp_importer_module, "ost_cab", original)

    def test_reserved_device_names_are_rejected_in_every_component(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for name in _RESERVED_DEVICE_MEMBER_NAMES:
            with self.subTest(name=name):
                self.assertIs(safe(name), False)

    def test_ordinary_names_that_only_resemble_device_names_stay_safe(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for name in (
            "nulls.ost",
            "console.pdf",
            "com10.pdf",
            "lpt.txt",
            "comm1",
            "com0.pdf",
            "lpt0",
            "com.pdf",
            "com1x.pdf",
            "xnul.pdf",
            "a.nul",
            "a.con.pdf",
            "nu.l",
            "conin.pdf",
            "docs\\auxiliary\\readme.pdf",
            "TempImages!.tmp\\com10.pdf",
            "TempImages!.tmp\\sub\\console.pdf",
            "Project.ost",
        ):
            with self.subTest(name=name):
                self.assertIs(safe(name), True)

    def test_drive_without_root_and_extended_prefixes_are_never_safe(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for name in _DRIVE_WITHOUT_ROOT_MEMBER_NAMES:
            with self.subTest(name=name):
                self.assertIs(safe(name), False)

    def test_package_inspection_rejects_these_names_with_the_exact_message(self):
        inspect = osp_importer_module._inspect_package
        folder = self._folder()
        unsafe_names = (
            *_RESERVED_DEVICE_MEMBER_NAMES,
            *_DRIVE_WITHOUT_ROOT_MEMBER_NAMES,
            *_import_workflow_hostile_cab_member_names(
                folder / "outside", folder / "extract"
            ).values(),
            "\\\\server\\share\\payload.ost",
            "payload.ost:stream",
            ".",
        )
        for name in unsafe_names:
            with self.subTest(name=name):
                with self.assertRaises(osp_importer_module._OspFormatError) as caught:
                    inspect(["Project.ost", name])
                self.assertEqual(
                    str(caught.exception), f"unsafe CAB member path: {name!r}"
                )

    def test_a_reserved_name_is_rejected_even_when_it_is_the_ost_member(self):
        with self.assertRaises(osp_importer_module._OspFormatError) as caught:
            osp_importer_module._inspect_package(["NUL.ost"])
        self.assertEqual(str(caught.exception), "unsafe CAB member path: 'NUL.ost'")

    def test_import_osp_rejects_these_names_before_extraction_or_import(self):
        for name in (*_RESERVED_DEVICE_MEMBER_NAMES, *_DRIVE_WITHOUT_ROOT_MEMBER_NAMES):
            with self.subTest(name=name):
                fake_cab = _import_workflow_FakeOspCab(names=["Project.ost", name])
                importer = _import_workflow_FakeImporter()
                self._use_cab(fake_cab)
                with (
                    patch.object(
                        osp_importer_module, "_create_extract_temp_dir"
                    ) as create,
                    self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        "source.osp", "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    ["Cannot import OSP source.osp: _OspFormatError"],
                )
                self.assertEqual(
                    _refusal(["Project.ost", name]),
                    f"unsafe CAB member path: {name!r}",
                )
                self.assertEqual(
                    [record.levelno for record in logs.records],
                    [osp_importer_module.logging.ERROR],
                )
                create.assert_not_called()
                self.assertEqual(fake_cab.extract_calls, [])
                self.assertEqual(importer.calls, [])

    def test_the_mutation_import_path_rejects_these_names_too(self):
        for name in ("con.pdf", "//?/"):
            with self.subTest(name=name):
                fake_cab = _import_workflow_FakeOspCab(names=["Project.ost", name])
                importer = _import_workflow_FakeImporter()
                self._use_cab(fake_cab)
                with (
                    self.assertLogs(osp_importer_module.logger, "ERROR") as logs,
                    self.assertRaises(ValueError) as caught,
                ):
                    OspImporter(importer).import_osp_mutation(
                        "source.osp", "target.sql", None, None
                    )
                self.assertEqual(
                    str(caught.exception),
                    OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED,
                )
                self.assertEqual(
                    str(caught.exception.__cause__),
                    f"unsafe CAB member path: {name!r}",
                )
                self.assertIn("_OspFormatError", logs.records[0].getMessage())
                self.assertEqual(fake_cab.extract_calls, [])
                self.assertEqual(importer.calls, [])

    def test_real_archives_with_these_member_names_are_rejected_unextracted(self):
        for name in ("nul", "NUL.ost", "docs\\con.pdf", "//?/", "\\\\?\\"):
            with self.subTest(name=name):
                folder = self._folder()
                work = folder / "work"
                source = folder / "source.bin"
                source.write_bytes(b"<XML_ROOT />")
                archive = folder / "package.osp"
                self.assertTrue(
                    osp_importer_module.ost_cab.create_cab_with_names(
                        [str(source), str(source)],
                        ["Project.ost", name],
                        str(archive),
                    )
                )
                importer = _import_workflow_FakeImporter()
                with (
                    patch.object(
                        osp_importer_module, "_create_extract_temp_dir"
                    ) as create,
                    patch.object(
                        osp_importer_module,
                        "get_default_working_dir",
                        return_value=work,
                    ),
                    self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        str(archive), "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    [f"Cannot import OSP {archive}: _OspFormatError"],
                )
                self.assertEqual(
                    _refusal(osp_importer_module.ost_cab.list_cab(str(archive))),
                    f"unsafe CAB member path: {name!r}",
                )
                create.assert_not_called()
                self.assertEqual(importer.calls, [])
                self.assertFalse(work.exists())

    def test_staged_image_names_reject_reserved_device_names(self):
        relative = osp_importer_module._image_destination_relative_path
        for member in (
            "TempImages!.tmp\\nul.pdf",
            "TempImages!.tmp\\CON.TIF",
            "TempImages!.tmp\\Sub\\aux.pdf",
            "TempImages!.tmp\\com1\\plan.pdf",
            "TempImages!.tmp\\Sub\\lpt\u00b2.pdf",
        ):
            with self.subTest(member=member):
                with self.assertRaises(osp_importer_module._OspFormatError) as caught:
                    relative(member)
                self.assertEqual(
                    str(caught.exception),
                    f"image staging name is a reserved device name: {member!r}",
                )
        self.assertEqual(relative("TempImages!.tmp\\console.pdf"), Path("console.pdf"))

    def test_a_reserved_image_destination_is_never_copied(self):
        tmp_path = self._folder()
        member = "TempImages!.tmp\\nul.pdf"
        _import_workflow__write_packaged_image(tmp_path, member, b"alpha")
        dest_dir = tmp_path / "dest"
        refs = [osp_importer_module._ImageReference("a.pdf", member)]
        with self.assertRaisesRegex(
            osp_importer_module._OspFormatError,
            r"^image staging name is a reserved device name: ",
        ):
            OspImporter(_import_workflow_FakeImporter())._copy_referenced_images(
                tmp_path, dest_dir, refs
            )
        self.assertFalse(dest_dir.exists())

    def test_every_numbered_device_name_and_only_those_are_reserved(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for device in ("com", "lpt", "COM", "LPT", "Com", "Lpt"):
            for digit in "123456789\u00b9\u00b2\u00b3":
                for name in (f"{device}{digit}", f"{device}{digit}.pdf"):
                    with self.subTest(name=name):
                        self.assertIs(safe(name), False)
            for suffix in ("0", "x", "10", "1a", "\u2074", "A"):
                name = f"{device}{suffix}.pdf"
                with self.subTest(name=name):
                    self.assertIs(safe(name), True)
        for name in ("con", "prn", "aux", "nul", "conin$", "conout$"):
            for variant in (name, name.upper(), name.title(), f"{name}.txt"):
                with self.subTest(name=variant):
                    self.assertIs(safe(variant), False)
        for name in ("conx", "nulX", "nul\t.txt", "nul\t", "aux_", "pr", "xcon"):
            with self.subTest(name=name):
                self.assertIs(safe(name), True)

    def test_only_spaces_and_the_extension_are_ignored_for_device_names(self):
        device = osp_importer_module._is_windows_device_name
        for part in ("nul", "nul ", "nul   ", "nul .txt", "NUL.a.b", "Com1 .x"):
            with self.subTest(part=part):
                self.assertIs(device(part), True)
        for part in (
            " nul",
            "nul\t",
            "nul\u00a0.txt",
            "nulX .txt",
            ".nul",
            "a.nul",
            "",
            "nul1",
        ):
            with self.subTest(part=part):
                self.assertIs(device(part), False)

    def test_only_page_rows_contribute_image_references_and_rewrites(self):
        members = _image_members("TempImages!.tmp\\plan.pdf")
        importer = OspImporter(_import_workflow_FakeImporter())
        root = parse_xml_text(
            "<Root><Other ImagePath='C:\\x\\plan.pdf'/>"
            "<BidPage ImagePath='C:\\x\\plan.pdf'/></Root>"
        )
        refs = importer._collect_image_references(root, members)
        self.assertEqual([ref.original_path for ref in refs], ["C:\\x\\plan.pdf"])
        only_other = parse_xml_text("<Root><Other ImagePath='C:\\x\\plan.pdf'/></Root>")
        with self.assertNoLogs(osp_importer_module.logger, level="WARNING"):
            self.assertEqual(
                importer._collect_image_references(only_other, members), []
            )
        with tempfile.TemporaryDirectory() as folder:
            ost_path = Path(folder, "Project.ost")
            ost_path.write_text(
                "<Root><Other ImagePath='C:\\x\\plan.pdf'/>"
                "<BidPage ImagePath='C:\\x\\plan.pdf'/></Root>",
                encoding="utf-8",
            )
            importer._rewrite_image_paths(
                parse_xml_file(ost_path),
                ost_path,
                {"C:\\x\\plan.pdf": "D:\\staged.pdf"},
            )
            parsed = parse_xml_file(ost_path).getroot()
            self.assertEqual(parsed.find("Other").get("ImagePath"), "C:\\x\\plan.pdf")
            self.assertEqual(parsed.find("BidPage").get("ImagePath"), "D:\\staged.pdf")

    def test_staging_helper_shares_one_copy_between_casefold_equal_members(self):
        tmp_path = self._folder()
        upper = "TempImages!.tmp\\Sub\\STRASSE.pdf"
        sharp = "TempImages!.tmp\\Sub\\Stra\u00dfe.pdf"
        _import_workflow__write_packaged_image(tmp_path, upper, b"alpha")
        _import_workflow__write_packaged_image(tmp_path, sharp, b"alpha")
        dest_dir = tmp_path / "dest"
        copied = OspImporter(_import_workflow_FakeImporter())._copy_referenced_images(
            tmp_path,
            dest_dir,
            [
                osp_importer_module._ImageReference("a.pdf", upper),
                osp_importer_module._ImageReference("b.pdf", sharp),
            ],
        )
        self.assertEqual(copied["a.pdf"], copied["b.pdf"])
        self.assertEqual(
            [path.name for path in dest_dir.rglob("*") if path.is_file()],
            ["STRASSE.pdf"],
        )


_TRAILING_DOT_OR_SPACE_MEMBER_NAMES = (
    "dir.\\plan.pdf",
    "dir \\plan.pdf",
    "file. ",
    "plan.pdf ",
    "plan.pdf.",
    "a..",
    "...",
    " ",
    "a\\ ",
    "a\\...\\x.pdf",
    "x\\a..\\y",
    ".. \\x",
    "a\\.. \\x.pdf",
    "Project.ost.",
    "Project.ost ",
    "TempImages!.tmp\\sheets.\\a.png",
    "TempImages!.tmp\\sheets \\a.png",
    "TempImages!.tmp\\a.png ",
    "TempImages!.tmp\\a.png.",
    "TempImages!.tmp/a. ",
    "dir./plan.pdf",
)
_PLAIN_DOT_AND_SPACE_MEMBER_NAMES = (
    "level 1\\plan v2.pdf",
    "TempImages!.tmp\\sheets\\a.b.png",
    "TempImages!.tmp\\sheets\\a.b.pdf",
    "TempImages!.tmp\\a b.pdf",
    "TempImages!.tmp/sub folder/a.b.c.tif",
    "a.b",
    " lead.pdf",
    ".hidden\\a.pdf",
    "x\\.y\\z.pdf",
    "Bid Trans v2.xml",
    "a b\\c d\\e f.pdf",
    "..X/a.pdf",
    "ends-with-x.pdf",
)


class OspImporterTrailingDotAndContainmentTests(unittest.TestCase):
    """Trailing dots/spaces and escaping destinations are refused before extraction."""

    def _folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def _use_cab(self, fake_cab):
        original = osp_importer_module.ost_cab
        osp_importer_module.ost_cab = fake_cab
        self.addCleanup(setattr, osp_importer_module, "ost_cab", original)

    def _sandbox(self):
        folder = self._folder()
        extract_root = folder / "extract"
        extract_root.mkdir()
        outside = folder / "outside"
        outside.mkdir()
        return folder, extract_root, outside

    def test_components_ending_in_a_dot_or_a_space_are_never_safe(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for name in _TRAILING_DOT_OR_SPACE_MEMBER_NAMES:
            with self.subTest(name=name):
                self.assertIs(safe(name), False)
                with self.assertRaises(osp_importer_module._OspFormatError) as caught:
                    osp_importer_module._inspect_package(["Project.ost", name])
                self.assertEqual(
                    str(caught.exception), f"unsafe CAB member path: {name!r}"
                )

    def test_names_with_inner_dots_and_spaces_stay_safe(self):
        safe = osp_importer_module._is_safe_cab_member_name
        for name in _PLAIN_DOT_AND_SPACE_MEMBER_NAMES:
            with self.subTest(name=name):
                self.assertIs(safe(name), True)
        inspectable = [
            name
            for name in _PLAIN_DOT_AND_SPACE_MEMBER_NAMES
            if not name.startswith("TempImages!.tmp") or name.endswith((".pdf", ".tif"))
        ]
        self.assertEqual(len(inspectable), len(_PLAIN_DOT_AND_SPACE_MEMBER_NAMES) - 1)
        package = osp_importer_module._inspect_package(["Project.ost", *inspectable])
        self.assertEqual(len(package.member_names), 1 + len(inspectable))
        self.assertIn("level 1\\plan v2.pdf", package.member_names)
        self.assertEqual(
            package.image_members_by_path,
            {
                "tempimages!.tmp\\sheets\\a.b.pdf": "TempImages!.tmp\\sheets\\a.b.pdf",
                "tempimages!.tmp\\a b.pdf": "TempImages!.tmp\\a b.pdf",
                "tempimages!.tmp\\sub folder\\a.b.c.tif": (
                    "TempImages!.tmp\\sub folder\\a.b.c.tif"
                ),
            },
        )

    def test_import_osp_rejects_trailing_dot_and_space_names_before_extraction(self):
        for name in _TRAILING_DOT_OR_SPACE_MEMBER_NAMES:
            with self.subTest(name=name):
                fake_cab = _import_workflow_FakeOspCab(names=["Project.ost", name])
                importer = _import_workflow_FakeImporter()
                self._use_cab(fake_cab)
                with (
                    patch.object(
                        osp_importer_module, "_create_extract_temp_dir"
                    ) as create,
                    self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        "source.osp", "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    ["Cannot import OSP source.osp: _OspFormatError"],
                )
                self.assertEqual(
                    _refusal(["Project.ost", name]),
                    f"unsafe CAB member path: {name!r}",
                )
                create.assert_not_called()
                self.assertEqual(fake_cab.extract_calls, [])
                self.assertEqual(importer.calls, [])

    def test_real_archives_with_trailing_dot_or_space_members_are_not_extracted(self):
        for name in ("dir.\\plan.pdf", "TempImages!.tmp\\sheets \\a.png", "plan.pdf."):
            with self.subTest(name=name):
                folder, extract_root, _outside = self._sandbox()
                source = folder / "source.bin"
                source.write_bytes(b"payload")
                archive = folder / "package.osp"
                self.assertTrue(
                    osp_importer_module.ost_cab.create_cab_with_names(
                        [str(source), str(source)],
                        ["Project.ost", name],
                        str(archive),
                    )
                )
                importer = _import_workflow_FakeImporter()
                with (
                    patch.object(
                        osp_importer_module,
                        "_create_extract_temp_dir",
                        return_value=extract_root,
                    ) as create,
                    self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        str(archive), "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    [f"Cannot import OSP {archive}: _OspFormatError"],
                )
                self.assertEqual(
                    _refusal(osp_importer_module.ost_cab.list_cab(str(archive))),
                    f"unsafe CAB member path: {name!r}",
                )
                create.assert_not_called()
                self.assertEqual(importer.calls, [])
                self.assertEqual(list(extract_root.iterdir()), [])

    def test_member_destinations_must_resolve_inside_the_extraction_folder(self):
        folder, extract_root, outside = self._sandbox()
        sibling = folder / "extract-sibling"
        sibling.mkdir()
        names = {
            **_import_workflow_hostile_cab_member_names(outside, extract_root),
            "sibling sharing the name prefix": "..\\extract-sibling\\payload.ost",
            "the extraction folder itself": "sub\\..",
            "trailing dot": "dir.\\plan.pdf",
            "trailing space": "dir \\plan.pdf",
            "dot dot space": ".. \\outside\\payload.ost",
            "dots": "...\\plan.pdf",
            "trailing dot in a later folder": "sub\\dir.\\plan.pdf",
            "trailing space in the last component": "sub\\plan.pdf ",
            "trailing space in a later folder": "TempImages!.tmp\\sheets \\a.pdf",
            "trailing dot in the last component": "a\\b\\plan.",
            "dot dot space in a later folder": "sub\\.. \\plan.pdf",
        }
        for label, name in names.items():
            with self.subTest(form=label, name=name):
                with self.assertRaises(osp_importer_module._OspFormatError) as caught:
                    osp_importer_module._create_cab_member_parent_dir(
                        extract_root, name
                    )
                self.assertEqual(
                    str(caught.exception), f"unsafe CAB member path: {name!r}"
                )
                self.assertEqual(list(outside.iterdir()), [])
                self.assertEqual(list(sibling.iterdir()), [])
                self.assertEqual(list(extract_root.iterdir()), [])

    def test_member_destinations_that_stay_inside_are_prepared(self):
        _folder, extract_root, outside = self._sandbox()
        for name in (
            "Project.ost",
            "TempImages!.tmp\\sheets\\level 1\\plan v2.pdf",
            "plan\\a.b.pdf",
        ):
            with self.subTest(name=name):
                osp_importer_module._create_cab_member_parent_dir(extract_root, name)
        self.assertTrue(
            (extract_root / "TempImages!.tmp" / "sheets" / "level 1").is_dir()
        )
        self.assertTrue((extract_root / "plan").is_dir())
        self.assertEqual(
            sorted(path.name for path in extract_root.iterdir()),
            ["TempImages!.tmp", "plan"],
        )
        self.assertEqual(list(outside.iterdir()), [])

    @skips.requires_windows
    def test_a_junction_that_leads_outside_the_extraction_folder_is_refused(self):

        folder, extract_root, outside = self._sandbox()
        sibling = folder / "extract-sibling"
        sibling.mkdir()
        inside = extract_root / "real"
        inside.mkdir()
        _winapi.CreateJunction(str(outside), str(extract_root / "escape"))
        _winapi.CreateJunction(str(inside), str(extract_root / "stay"))
        # A sibling whose path merely starts with the extraction folder's path.
        _winapi.CreateJunction(str(sibling), str(extract_root / "sib"))
        # A junction back to the extraction folder itself.
        _winapi.CreateJunction(str(extract_root), str(extract_root / "loop"))
        for name in (
            "escape\\sub\\payload.ost",
            "sib\\sub\\payload.ost",
            "sib\\payload.ost",
            "loop",
        ):
            with self.subTest(name=name):
                with self.assertRaises(osp_importer_module._OspFormatError) as caught:
                    osp_importer_module._create_cab_member_parent_dir(
                        extract_root, name
                    )
                self.assertEqual(
                    str(caught.exception), f"unsafe CAB member path: {name!r}"
                )
                self.assertEqual(list(outside.iterdir()), [])
                self.assertEqual(list(sibling.iterdir()), [])
        osp_importer_module._create_cab_member_parent_dir(
            extract_root, "stay\\sub\\plan.pdf"
        )
        self.assertTrue((inside / "sub").is_dir())
        self.assertEqual(list(outside.iterdir()), [])

    def test_import_osp_refuses_escaping_destinations_even_if_the_name_check_fails(
        self,
    ):
        for label in (
            "absolute",
            "rooted",
            "relative",
            "relative with forward slashes",
        ):
            with self.subTest(form=label):
                _folder, extract_root, outside = self._sandbox()
                name = _import_workflow_hostile_cab_member_names(outside, extract_root)[
                    label
                ]
                fake_cab = _import_workflow_FakeOspCab(names=["Project.ost", name])
                importer = _import_workflow_FakeImporter()
                self._use_cab(fake_cab)
                with (
                    patch.object(
                        osp_importer_module,
                        "_is_safe_cab_member_name",
                        return_value=True,
                    ),
                    patch.object(
                        osp_importer_module,
                        "_create_extract_temp_dir",
                        return_value=extract_root,
                    ),
                    self.assertLogs(osp_importer_module.logger, level="DEBUG") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        "source.osp", "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                normalised = "\\".join(PureWindowsPath(name.replace("/", "\\")).parts)
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    ["Cannot import OSP source.osp: _OspFormatError"],
                )
                with self.assertRaises(osp_importer_module._OspFormatError) as refused:
                    osp_importer_module._cab_member_destination(
                        extract_root, normalised
                    )
                self.assertEqual(
                    str(refused.exception), f"unsafe CAB member path: {normalised!r}"
                )
                self.assertEqual(fake_cab.extract_calls, [])
                self.assertEqual(importer.calls, [])
                self.assertEqual(list(outside.iterdir()), [])
                self.assertFalse(extract_root.exists())


class OspImportResultTests(unittest.TestCase):
    """A damaged OSP gives the damaged-file status with the OSP sentence the
    queued import shows; an unexpected failure gives no sentence of its own."""

    def _use_cab(self, fake_cab):
        original = osp_importer_module.ost_cab
        osp_importer_module.ost_cab = fake_cab
        self.addCleanup(setattr, osp_importer_module, "ost_cab", original)

    def _import(self, importer):
        with self.assertLogs(osp_importer_module.logger, level="ERROR"):
            return OspImporter(importer).import_osp(
                "source.osp", "target.mdb", "project-1"
            )

    def test_a_damaged_package_or_embedded_ost_is_damaged(self):

        for label, fake_cab in (
            ("archive", _FailingExtractCab()),
            ("embedded ost", _import_workflow_FakeOspCab(ost_xml="<XML_ROOT>")),
        ):
            with self.subTest(case=label):
                self._use_cab(fake_cab)
                result = self._import(_import_workflow_FakeImporter())
                self.assertEqual(
                    (result.status, result.message),
                    (
                        ImportStatus.DAMAGED,
                        OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED,
                    ),
                )

    def test_an_unexpected_failure_has_no_sentence_of_its_own(self):

        class RaisingImporter(_import_workflow_FakeImporter):
            def import_ost(self, source_path, target_path, project_uid=None):
                raise _importer_exploded()

        self._use_cab(_import_workflow_FakeOspCab())
        result = self._import(RaisingImporter())
        self.assertEqual((result.status, result.message), (ImportStatus.UNEXPECTED, ""))


@skips.requires_windows
class OspImporterLongPathTests(unittest.TestCase):
    """Long picture names stay in the normal temporary folder; every folder the
    importer asks for outside the test folder is refused before it is made."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.working = self.root / "w"
        real_mkdir = Path.mkdir

        def guarded_mkdir(path, *args, **kwargs):
            plain = Path(str(path).removeprefix("\\\\?\\"))
            if not plain.is_relative_to(self.root):
                raise _folder_outside_the_test(plain)
            return real_mkdir(path, *args, **kwargs)

        for patcher in (
            patch.object(Path, "mkdir", guarded_mkdir),
            patch.object(
                osp_importer_module,
                "get_default_working_dir",
                return_value=self.working,
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _temp_folder(self, length):
        folder = self.root / "t"
        while length - len(str(folder)) > _LONGEST_FOLDER_NAME:
            folder /= "t" * _LONGEST_FOLDER_NAME
        folder = folder.with_name(folder.name + "t" * (length - len(str(folder))))
        self.assertEqual(len(str(folder)), length)
        Path(f"\\\\?\\{folder}").mkdir(parents=True)
        patcher = patch.object(
            osp_importer_module.tempfile, "gettempdir", return_value=str(folder)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return folder

    def _use_cab(self, names, ost_xml="<XML_ROOT />"):
        fake_cab = _import_workflow_FakeOspCab(names=names, ost_xml=ost_xml)
        patcher = patch.object(osp_importer_module, "ost_cab", fake_cab)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake_cab

    def _import_two_long_pictures(self, ost_name):
        pictures = ["1" + _LONG_PICTURE_NAME, "2" + _LONG_PICTURE_NAME]
        temp = self._temp_folder(_WINDOWS_PATH_LIMIT - len(_LONG_PICTURE_NAME))
        pages = "".join(f'<BidPage ImagePath="Q:\\{name}" />' for name in pictures)
        fake_cab = self._use_cab(
            [ost_name, *(f"TempImages!.tmp\\{name}" for name in pictures)],
            f"<XML_ROOT>{pages}</XML_ROOT>",
        )
        importer = _StagedOstRecorder()
        self.assertIs(
            OspImporter(importer).import_osp("source.osp", "target.mdb", "project-1"),
            True,
        )
        self.assertEqual(fake_cab.root.parent, temp)
        self.assertEqual(list(temp.iterdir()), [])
        return importer.staged[0], pictures

    def test_long_picture_names_stay_in_the_temp_folder_and_keep_their_names(self):
        (_path, existed, text), pictures = self._import_two_long_pictures("Project.ost")
        self.assertTrue(existed)
        copied = [self.working / "Project" / name for name in pictures]
        self.assertEqual(
            [page.get("ImagePath") for page in parse_xml_text(text).iter("BidPage")],
            [str(path) for path in copied],
        )
        self.assertEqual(sorted((self.working / "Project").iterdir()), copied)
        for path in copied:
            self.assertEqual(path.read_bytes(), b"packaged")

    def test_a_long_ost_name_is_read_from_a_short_path_and_names_the_folder(self):
        bid_name = "b" * 100
        (path, existed, _text), pictures = self._import_two_long_pictures(
            f"{bid_name}.ost"
        )
        self.assertTrue(existed)
        self.assertLess(len(str(path)), _WINDOWS_PATH_LIMIT)
        self.assertEqual(path.suffix, ".ost")
        self.assertEqual([p.name for p in self.working.iterdir()], [bid_name])
        self.assertEqual(
            sorted(p.name for p in (self.working / bid_name).iterdir()), pictures
        )

    def test_only_members_with_a_long_path_are_renamed(self):
        root = self._temp_folder(_WINDOWS_PATH_LIMIT - len(_LONG_PICTURE_NAME))
        long_member = f"TempImages!.tmp\\{_LONG_PICTURE_NAME}"
        short_member = "TempImages!.tmp\\a.pdf"
        for member in (long_member, short_member):
            osp_importer_module._create_cab_member_parent_dir(root, member)
            osp_importer_module._cab_member_path(root, member).write_bytes(
                member.encode()
            )
        members = (long_member, short_member, "TempImages!.tmp\\missing.pdf")
        osp_importer_module._shorten_long_member_paths(root, members)
        self.assertEqual(
            osp_importer_module._unpacked_member_path(root, short_member),
            root / "TempImages!.tmp" / "a.pdf",
        )
        shortened = osp_importer_module._unpacked_member_path(root, long_member)
        self.assertEqual((shortened.parent, shortened.suffix), (root, ".pdf"))
        for member in (long_member, short_member):
            self.assertEqual(
                osp_importer_module._unpacked_member_path(root, member).read_bytes(),
                member.encode(),
            )

    def test_a_long_picture_that_was_not_extracted_is_a_damaged_package(self):
        self._temp_folder(_WINDOWS_PATH_LIMIT - len(_LONG_PICTURE_NAME))
        fake_cab = self._use_cab(
            ["Project.ost", f"TempImages!.tmp\\{_LONG_PICTURE_NAME}"],
            f'<XML_ROOT><BidPage ImagePath="Q:\\{_LONG_PICTURE_NAME}" /></XML_ROOT>',
        )
        real_extract = fake_cab.extract_cab

        def extract_without_the_picture(source_path, output_dir):
            fake_cab.names = fake_cab.names[:1]
            return real_extract(source_path, output_dir)

        importer = _import_workflow_FakeImporter()
        with (
            patch.object(fake_cab, "extract_cab", extract_without_the_picture),
            self.assertLogs(osp_importer_module.logger, level="ERROR"),
        ):
            result = OspImporter(importer).import_osp("source.osp", "target.mdb")
        self.assertIs(result.status, ImportStatus.DAMAGED)
        self.assertEqual(importer.calls, [])

    def test_a_temp_folder_that_is_too_long_refuses_with_a_message(self):
        temp = self._temp_folder(_WINDOWS_PATH_LIMIT - 20)
        fake_cab = self._use_cab(["Project.ost"])
        importer = _import_workflow_FakeImporter()
        osp_importer = OspImporter(importer)
        with self.assertLogs(osp_importer_module.logger, level="ERROR") as logs:
            result = osp_importer.import_osp("source.osp", "target.mdb", "project-1")
        self.assertFalse(result)
        self.assertEqual(
            result.message,
            OSP_IMPORTER_MESSAGE_THE_PATH_OF_THE_WINDOWS_TEMPORARY_FOLDER,
        )
        with (
            self.assertLogs(osp_importer_module.logger, level="ERROR"),
            self.assertRaises(ValueError) as caught,
        ):
            osp_importer.import_osp_mutation(
                "source.osp", "target.sql", "project-1", object()
            )
        self.assertEqual(
            str(caught.exception),
            OSP_IMPORTER_MESSAGE_THE_PATH_OF_THE_WINDOWS_TEMPORARY_FOLDER,
        )
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["Cannot import OSP source.osp: _TempFolderTooLongError"],
        )
        self.assertEqual((fake_cab.extract_calls, importer.calls), ([], []))
        self.assertEqual(os.listdir(f"\\\\?\\{temp}"), [])

    def test_the_temp_folder_is_accepted_up_to_the_exact_limit(self):
        name = "plan.ost"
        longest = _WINDOWS_PATH_LIMIT - 1 - len(f"\\ostv_osp_12345678\\{name}")
        create = osp_importer_module._create_extract_temp_dir
        temp = self._temp_folder(longest)
        created = create((name,))
        self.assertEqual(created.parent, temp)
        self.assertEqual(len(str(created / name)), _WINDOWS_PATH_LIMIT - 1)
        with self.assertRaises(osp_importer_module._TempFolderTooLongError):
            create((name + "x",))


class OspImporterFailedCommitTests(unittest.TestCase):
    def test_a_failed_commit_reaches_the_caller_and_the_folder_is_removed(self):
        fake_cab = _import_workflow_FakeOspCab()

        class FailedCommitImporter:
            def import_ost(self, *_args):
                raise DatabaseCommitError

        with (
            patch.object(osp_importer_module, "ost_cab", fake_cab),
            self.assertNoLogs(osp_importer_module.logger),
            self.assertRaises(DatabaseCommitError),
        ):
            OspImporter(FailedCommitImporter()).import_osp("in.osp", "target.mdb")
        self.assertFalse(fake_cab.root.exists())


class OspImporterHostileXmlTests(unittest.TestCase):
    def test_a_doctype_entity_expansion_or_external_entity_is_corrupt_ost_data(self):
        for label, document in hostile_documents("XML_ROOT").items():
            with self.subTest(label=label):
                fake_cab = _import_workflow_FakeOspCab(ost_xml=document)
                importer = _import_workflow_FakeImporter()
                with (
                    patch.object(osp_importer_module, "ost_cab", fake_cab),
                    self.assertLogs(osp_importer_module.logger, level="ERROR") as logs,
                ):
                    result = OspImporter(importer).import_osp(
                        "hostile.osp", "target.mdb", "project-1"
                    )
                self.assertFalse(result)
                self.assertIn("embedded OST data is corrupt", "\n".join(logs.output))
                self.assertEqual(importer.calls, [])
                self.assertFalse(fake_cab.root.exists())
