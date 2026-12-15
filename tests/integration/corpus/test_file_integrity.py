import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.infrastructure.mdb.importers import (
    osp_importer as osp_importer_module,
)
from ost_visualizer.infrastructure.mdb.xml_documents import (
    parse_xml_file,
)
from ost_visualizer.infrastructure.pdf_metadata_provider import (
    NativePdfMetadataProvider,
)
from tests.helpers import skips
from tests.paths import TESTS_ROOT
from tests.presentation.services.ai_takeoff_pdf_support import write_content_pdf

CORPUS_ENV_VAR = "OSTV_PRESENTATION_CORPUS_DIR"
DEFAULT_CORPUS_DIR = TESTS_ROOT / "presentation_corpus"
CORPUS_SUFFIXES = {".ost", ".osp", ".pdf", ".mdb"}


def _could_not_write(name) -> AssertionError:
    return AssertionError(f"could not write {name}")


def _corpus_root() -> Path:
    configured = os.environ.get(CORPUS_ENV_VAR)
    return Path(configured) if configured else DEFAULT_CORPUS_DIR


def _relative_corpus_name(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def _is_safe_cab_member(name: str) -> bool:
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized:
        return False
    return all(part not in ("", ".", "..") for part in normalized.split("/"))


def _file_problem(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".ost":
        try:
            parse_xml_file(path)
        except ET.ParseError as exc:
            return f"not XML: {exc}"
        return None
    if suffix == ".osp":
        names = list(osp_importer_module.ost_cab.list_cab(str(path)))
        if not names:
            return "no CAB members"
        if not any(name.lower().endswith(".ost") for name in names):
            return "no .ost member"
        unsafe = [name for name in names if not _is_safe_cab_member(name)]
        return f"unsafe members {unsafe}" if unsafe else None
    if suffix == ".pdf":
        info = NativePdfMetadataProvider().get_page_info(str(path), 0)
        if info.status != "ok":
            return f"status {info.status}"
        return None if info.page_count > 0 else "no pages"
    return None if path.stat().st_size > 0 else "empty"


def _corpus_report(root: Path) -> tuple[list[str], dict[str, str]]:
    files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in CORPUS_SUFFIXES
    )
    names = [_relative_corpus_name(path, root) for path in files]
    problems = {}
    for name, path in zip(names, files, strict=False):
        problem = _file_problem(path)
        if problem is not None:
            problems[name] = problem
    return names, problems


def _write_osp(folder: Path, members: dict[str, bytes], name: str) -> Path:
    sources = []
    for index, content in enumerate(members.values()):
        source = folder / f"member_{name}_{index}.bin"
        source.write_bytes(content)
        sources.append(str(source))
    archive = folder / name
    if not osp_importer_module.ost_cab.create_cab_with_names(
        sources, list(members), str(archive)
    ):
        raise _could_not_write(name)
    for source in sources:
        Path(source).unlink()
    return archive


class PresentationCorpusConventionTests(unittest.TestCase):
    def test_a_generated_corpus_has_basic_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "nested").mkdir()
            (root / "plan.ost").write_text('<XML_ROOT><Bid UID="1" /></XML_ROOT>')
            _write_osp(
                root,
                {"Project.ost": b"<XML_ROOT />", "BidTrans.xml": b"<x />"},
                "package.osp",
            )
            write_content_pdf(root / "nested" / "sheet.pdf", "0 0 m 10 10 l S\n")
            (root / "nested" / "copy.mdb").write_bytes(b"Standard Jet DB")
            (root / "notes.txt").write_text("not part of the corpus")
            names, problems = _corpus_report(root)
        self.assertEqual(
            names, ["nested/copy.mdb", "nested/sheet.pdf", "package.osp", "plan.ost"]
        )
        self.assertEqual(problems, {})

    def test_damaged_corpus_files_are_each_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "broken.ost").write_text("<XML_ROOT>")
            (root / "broken.pdf").write_bytes(b"%PDF-1.4 not a document")
            (root / "empty.mdb").write_bytes(b"")
            _write_osp(root, {"BidTrans.xml": b"<x />"}, "no_ost.osp")
            _write_osp(root, {"../escape.ost": b"<XML_ROOT />"}, "unsafe.osp")
            names, problems = _corpus_report(root)
        self.assertEqual(len(names), 5)
        self.assertEqual(sorted(problems), sorted(names))
        self.assertTrue(problems["broken.ost"].startswith("not XML"))
        self.assertEqual(problems["empty.mdb"], "empty")
        self.assertEqual(problems["no_ost.osp"], "no .ost member")
        self.assertIn("../escape.ost", problems["unsafe.osp"])

    @skips.unless(_corpus_root().is_dir(), skips.PRESENTATION_CORPUS)
    def test_optional_local_corpus_files_have_basic_integrity(self):
        names, problems = _corpus_report(_corpus_root())
        self.assertTrue(names, f"no corpus files under {_corpus_root()}")
        self.assertEqual(problems, {})


if __name__ == "__main__":
    unittest.main()
