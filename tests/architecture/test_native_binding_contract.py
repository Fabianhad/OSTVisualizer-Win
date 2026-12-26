"""Every native module exposes what its nanobind source binds.

The .pyd files are not tracked, so a source change without a rebuild leaves the
old binary in place; the callers then fail far away (an export reports only an
unexpected error). This test names the module, the missing members and the
rebuild command instead.
"""

import hashlib
import importlib
import importlib.util
import re
import unittest

from PySide6 import QtCore

from tests.paths import REPO_ROOT

_SPEC = importlib.util.spec_from_file_location(
    "check_architecture_for_binding_tests",
    REPO_ROOT / "tools" / "check_architecture.py",
)
check_architecture = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_architecture)

SOURCE_DIR = REPO_ROOT / "cpp_extensions" / "src"
_MODULE_RE = re.compile(r"NB_MODULE\(\s*(\w+)")
# The names a binding source gives Python: functions, methods, fields,
# properties and enum values, module constants, and bound classes and enums.
_BOUND_NAME_RE = re.compile(
    r'\.(?:def|def_rw|def_ro|def_prop_ro|def_prop_rw|def_static|value)\(\s*"(\w+)"'
    r'|\bm\.attr\(\s*"(\w+)"'
    r'|nb::(?:class_|enum_)<[^;]*?>\(\s*m\s*,\s*"(\w+)"'
)
AGENTS_MD = REPO_ROOT / "AGENTS.md"
SCRIPTS_DIR = REPO_ROOT / "scripts"
NATIVE_BUILD_MODULE = SCRIPTS_DIR / "native-module-build.psm1"
RELEASE_BUILD_SCRIPTS = ("build.ps1", "build-visualizer.ps1")
_NUITKA_CALL_RE = re.compile(r"nuitka @")
_DOCUMENTED_REBUILD_RE = re.compile(
    r"cmake --build cpp_extensions/build --config Release --target ([\w ]+)`"
)
CMAKE_LISTS = REPO_ROOT / "cpp_extensions" / "CMakeLists.txt"
_DOCK_SOURCES_RE = re.compile(r"set\(DOCK_SOURCES\s+(.*?)\)", re.DOTALL)
REBUILD_COMMAND = (
    "cmake --build cpp_extensions/build --config Release --target {module} "
    "(configure cpp_extensions/build first with scripts/setup-cpp.ps1 "
    "when it does not exist)"
)


def binding_sources():
    sources = {}
    for path in sorted(SOURCE_DIR.rglob("*.cpp")):
        text = path.read_text(encoding="utf-8", errors="replace")
        match = _MODULE_RE.search(text)
        if match:
            sources[match.group(1)] = text
    return sources


def bound_names(source):
    return {
        next(name for name in groups if name)
        for groups in _BOUND_NAME_RE.findall(source)
    } - {"__init__"}


def exposed_names(module):
    names = set(dir(module))
    for name in dir(module):
        value = getattr(module, name)
        if isinstance(value, type):
            names.update(dir(value))
    return names


def import_native(module_name):
    importlib.import_module("PySide6.QtWidgets")
    package = "ost_visualizer." + check_architecture.PYD_ALLOWED_DIRS[
        module_name
    ].replace("/", ".")
    return importlib.import_module(f"{package}.{module_name}")


def dock_source_files():
    listed = _DOCK_SOURCES_RE.search(CMAKE_LISTS.read_text(encoding="utf-8"))
    return [SOURCE_DIR.parent / name for name in listed.group(1).split()]


def dock_source_digest(paths):
    digests = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
    return hashlib.sha256("".join(digests).encode("ascii")).hexdigest()


def missing_members(source, module):
    return sorted(bound_names(source) - exposed_names(module))


class NativeBindingContractTests(unittest.TestCase):
    def test_every_native_module_has_one_binding_source(self):
        self.assertEqual(
            set(binding_sources()), set(check_architecture.PYD_ALLOWED_DIRS)
        )

    def test_the_bound_names_are_read_from_the_source(self):
        source = """
            nb::class_<PDFWriter::PageExportData>(m, "PageExportData")
                .def(nb::init<>())
                .def_rw("tint_layers", &PageExportData::tint_layers)
                .def_prop_ro("size", &Size::get);
            nb::enum_<Kind>(m, "Kind").value("LINE", Kind::Line);
            m.def("merge_pages", &merge, nb::arg("pages"));
            m.def(
                "wrapped", &f);
            m.attr("__version__") = "1.0";
            if (nb::hasattr(item, "metadata")) { item.attr("metadata"); }
        """
        self.assertEqual(
            bound_names(source),
            {
                "PageExportData",
                "tint_layers",
                "size",
                "Kind",
                "LINE",
                "merge_pages",
                "wrapped",
                "__version__",
            },
        )

    def test_a_missing_member_is_named(self):
        class _PageExportData:
            dpi = 0

        module = type("stale_module", (), {"PageExportData": _PageExportData})
        source = (
            'nb::class_<PageExportData>(m, "PageExportData")'
            '.def_rw("dpi", &P::dpi).def_rw("tint_layers", &P::tint_layers);'
        )
        self.assertEqual(missing_members(source, module), ["tint_layers"])

    def test_every_native_module_exposes_what_its_source_binds(self):
        for module_name, source in binding_sources().items():
            with self.subTest(module=module_name):
                try:
                    module = import_native(module_name)
                except ImportError as error:
                    self.fail(
                        f"native module {module_name} cannot be imported "
                        f"({error}); build it: "
                        + REBUILD_COMMAND.format(module=module_name)
                    )
                missing = missing_members(source, module)
                self.assertEqual(
                    missing,
                    [],
                    f"native module {module_name} ({module.__file__}) is older "
                    f"than its source: missing {', '.join(missing)}; rebuild it: "
                    + REBUILD_COMMAND.format(module=module_name),
                )

    def test_the_dock_module_was_compiled_for_the_qt_that_pyside_runs(self):
        self.assertEqual(
            import_native("ost_dock").QT_VERSION,
            QtCore.qVersion(),
            "rebuild it with the matching Qt SDK: "
            + REBUILD_COMMAND.format(module="ost_dock"),
        )

    def test_the_dock_module_was_built_from_the_current_sources(self):
        self.assertEqual(
            import_native("ost_dock").SOURCE_DIGEST,
            dock_source_digest(dock_source_files()),
            "ost_dock is older than its source; rebuild it: "
            + REBUILD_COMMAND.format(module="ost_dock"),
        )

    def test_the_dock_digest_covers_every_dock_source_file(self):
        on_disk = {
            SOURCE_DIR / "module_dock.cpp",
            *(SOURCE_DIR / "dock").iterdir(),
        }
        self.assertEqual(set(dock_source_files()), on_disk)

    def test_the_documented_rebuild_command_lists_every_native_target(self):
        commands = _DOCUMENTED_REBUILD_RE.findall(AGENTS_MD.read_text(encoding="utf-8"))
        self.assertEqual(len(commands), 1)
        self.assertEqual(
            sorted(commands[0].split()), sorted(check_architecture.PYD_ALLOWED_DIRS)
        )

    def test_the_native_build_step_builds_every_target_then_checks_this_contract(
        self,
    ):
        module = NATIVE_BUILD_MODULE.read_text(encoding="utf-8")
        build = module.index(
            "cmake --build $NativeBuildDir --config Release --parallel"
        )
        check = module.index(
            "-m unittest tests.architecture.test_native_binding_contract"
        )
        self.assertLess(build, check)

    def test_each_release_build_runs_the_native_build_step_before_nuitka(self):
        for name in RELEASE_BUILD_SCRIPTS:
            with self.subTest(script=name):
                script = (SCRIPTS_DIR / name).read_text(encoding="utf-8")
                self.assertIn(
                    "Import-Module (Join-Path $PSScriptRoot "
                    "'native-module-build.psm1') -Force",
                    script,
                )
                step = script.index(
                    "Invoke-NativeModuleBuild -ProjectRoot $ProjectRoot"
                )
                activation = script.index(". $ActivateScript")
                first_nuitka = _NUITKA_CALL_RE.search(script).start()
                self.assertLess(activation, step)
                self.assertLess(step, first_nuitka)


if __name__ == "__main__":
    unittest.main()
