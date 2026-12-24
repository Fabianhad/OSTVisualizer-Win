"""Fail a native test when the binary it loads is older than its C++ sources."""

from pathlib import Path

from tests.paths import REPO_ROOT

SOURCE_ROOT = REPO_ROOT / "cpp_extensions" / "src"
SOURCES = {
    "ost_pdf": (
        "module_pdf.cpp",
        "pdf/pdf_renderer.cpp",
        "pdf/pdf_renderer.hpp",
    ),
    "ost_pdf_writer": (
        "module_pdf_writer.cpp",
        "common/page_transform.hpp",
        "pdf/pdf_writer.cpp",
        "pdf/pdf_writer.hpp",
        "pdf/bluebeam_annotation.cpp",
        "pdf/bluebeam_annotation.hpp",
    ),
}


def _binary_is_older(name, sources) -> AssertionError:
    return AssertionError(
        f"{name} is older than its C++ sources ({', '.join(sources)}). Rebuild it: "
        f"cmake --build cpp_extensions/build --config Release --target {name}"
    )


def require_current_build(module, source_root: Path = SOURCE_ROOT) -> None:
    name = module.__name__.rpartition(".")[2]
    built = Path(module.__file__).stat().st_mtime
    newer = [
        source
        for source in SOURCES[name]
        if (source_root / source).stat().st_mtime > built
    ]
    if newer:
        raise _binary_is_older(name, newer)
