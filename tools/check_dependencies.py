"""Fail when the runtime dependencies drift from what production code imports.
Production code is ost_visualizer/ and the three entry scripts. Every import is
read from the syntax tree, including imports inside functions, try blocks and
conditions, and importlib.import_module or __import__ calls with a literal name.
Checks:
- every third-party import maps to a distribution in requirements.txt
  (IMPORT_DISTRIBUTIONS), and every requirement is imported or listed in
  BUILD_ONLY_REQUIREMENTS with a reason;
- the PySide6 modules imported are exactly QT_MODULES;
- no module that production imports is excluded by the desktop build's
  --nofollow-import-to arguments ($CommonNofollowArgs and $DesktopTrimArgs in
  the build scripts; built-in modules are exempt: Nuitka cannot exclude them);
- when $DesktopTrimArgs drops the Qt tls plugins, production code uses no Qt
  TLS class (TLS_CLASS_PREFIXES); when it drops platform plugins, production
  code never selects a Qt platform (PLATFORM_SELECTORS).
Usage: python tools/check_dependencies.py
"""

import ast
import re
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.console import echo

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "ost_visualizer"
ENTRY_SCRIPTS = ("Visualizer.py", "McpServer.py", "McpTakeoffServer.py")
REQUIREMENTS = "requirements.txt"
BUILD_SCRIPTS = ("scripts/build.ps1", "scripts/build-visualizer.ps1")
QT_MODULES = frozenset({"QtCore", "QtGui", "QtNetwork", "QtSvg", "QtWidgets"})
IMPORT_DISTRIBUTIONS = {
    "PySide6": "PySide6",
    "shiboken6": "PySide6",
    "pyodbc": "pyodbc",
    "ntsecuritycon": "pywin32",
    "pythoncom": "pywin32",
    "pywintypes": "pywin32",
    "win32api": "pywin32",
    "win32com": "pywin32",
    "win32con": "pywin32",
    "win32event": "pywin32",
    "win32file": "pywin32",
    "win32net": "pywin32",
    "win32netcon": "pywin32",
    "win32security": "pywin32",
    "winerror": "pywin32",
}
BUILD_ONLY_REQUIREMENTS = {
    "Nuitka": (
        "Packaging tool run by scripts/build*.ps1; the app never imports it and "
        "every build excludes it with --nofollow-import-to."
    ),
}
TLS_CLASS_PREFIXES = ("QSsl", "QDtls", "QNetworkAccessManager", "QNetworkRequest")
PLATFORM_SELECTORS = ("QT_QPA_PLATFORM", "-platform")
_REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_NOFOLLOW = re.compile(r"--nofollow-import-to=([^'\"\s]+)")
_NOINCLUDE_PLUGINS = re.compile(r"--noinclude-qt-plugins=([^'\"\s]+)")
_NOINCLUDE_PLATFORM_DLL = re.compile(r"--noinclude-dlls=[^'\"\s]*qt-plugins/platforms/")
_DESKTOP_BLOCK = re.compile(
    r"^\$(CommonNofollowArgs|DesktopTrimArgs) = @\((.*?)^\)", re.MULTILINE | re.DOTALL
)


def production_files(root=REPO_ROOT):
    files = [root / name for name in ENTRY_SCRIPTS if (root / name).exists()]
    files.extend(sorted((root / PACKAGE).rglob("*.py")))
    return files


def _literal_import(node):
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name not in ("import_module", "__import__") or not node.args:
        return None
    argument = node.args[0]
    if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
        return argument.value
    return None


def collect_imports(files, root=REPO_ROOT):
    imports = {}
    names = set()
    strings = set()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        where = path.relative_to(root).as_posix()
        for node in ast.walk(tree):
            found = []
            if isinstance(node, ast.Import):
                found = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                found = [node.module]
                if node.module == "PySide6":
                    found.extend(f"PySide6.{alias.name}" for alias in node.names)
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.Call):
                literal = _literal_import(node)
                if literal:
                    found = [literal]
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                strings.add(node.value)
            for module in found:
                imports.setdefault(module, f"{where}:{node.lineno}")
    return imports, names, strings


def read_requirements(path):
    declared = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0]
        match = _REQUIREMENT_NAME.match(line)
        if match:
            declared.append(match.group(1))
    return declared


def desktop_argument_blocks(text):
    return "\n".join(
        match.group(2) for match in _DESKTOP_BLOCK.finditer(text.replace("\r\n", "\n"))
    )


def read_build_arguments(paths):
    nofollow = {}
    dropped_plugins = set()
    drops_platforms = False
    for path in paths:
        text = desktop_argument_blocks(path.read_text(encoding="utf-8"))
        for match in _NOFOLLOW.finditer(text):
            for module in match.group(1).split(","):
                if module:
                    nofollow.setdefault(module, path.name)
        for match in _NOINCLUDE_PLUGINS.finditer(text):
            dropped_plugins.update(filter(None, match.group(1).split(",")))
        drops_platforms = drops_platforms or bool(_NOINCLUDE_PLATFORM_DLL.search(text))
    return nofollow, dropped_plugins, drops_platforms


def _excluded_by(module, nofollow):
    parts = module.split(".")
    for index in range(len(parts), 0, -1):
        prefix = ".".join(parts[:index])
        if prefix in nofollow:
            return prefix
    return None


def check(root=REPO_ROOT):
    findings = []
    imports, names, strings = collect_imports(production_files(root), root)
    stdlib = set(sys.stdlib_module_names)
    declared = read_requirements(root / REQUIREMENTS)
    declared_keys = {name.lower(): name for name in declared}
    used_distributions = set()
    for module, where in sorted(imports.items()):
        top = module.split(".")[0]
        if top == PACKAGE or top in stdlib:
            continue
        distribution = IMPORT_DISTRIBUTIONS.get(top)
        if distribution is None:
            findings.append(
                f"{where}: '{top}' is imported but has no entry in IMPORT_DISTRIBUTIONS"
            )
            continue
        if distribution.lower() not in declared_keys:
            findings.append(
                f"{where}: '{top}' needs '{distribution}', which {REQUIREMENTS} does not declare"
            )
            continue
        used_distributions.add(distribution.lower())
    for name in declared:
        if name.lower() in used_distributions:
            continue
        reason = BUILD_ONLY_REQUIREMENTS.get(name, "")
        if not reason.strip():
            findings.append(
                f"{REQUIREMENTS}: '{name}' is declared but production code never imports it"
            )
    findings.extend(
        f"BUILD_ONLY_REQUIREMENTS: '{name}' is not in {REQUIREMENTS}"
        for name in sorted(BUILD_ONLY_REQUIREMENTS)
        if name.lower() not in declared_keys
    )
    imported_qt = {
        module.split(".")[1] for module in imports if module.startswith("PySide6.")
    }
    findings.extend(
        f"{imports['PySide6.' + module]}: PySide6.{module} is imported but not listed in QT_MODULES"
        for module in sorted(imported_qt - QT_MODULES)
    )
    findings.extend(
        f"QT_MODULES: PySide6.{module} is listed but production code never imports it"
        for module in sorted(QT_MODULES - imported_qt)
    )
    nofollow, dropped_plugins, drops_platforms = read_build_arguments(
        [root / path for path in BUILD_SCRIPTS]
    )
    builtins = set(sys.builtin_module_names)
    for module, where in sorted(imports.items()):
        excluded = _excluded_by(module, nofollow)
        if excluded and module.split(".")[0] not in builtins:
            findings.append(
                f"{where}: '{module}' is imported but {nofollow[excluded]} "
                f"excludes '{excluded}' with --nofollow-import-to"
            )
    if "tls" in dropped_plugins:
        findings.extend(
            f"production code uses '{name}', but a build script drops the Qt tls plugins"
            for name in sorted(names)
            if name.startswith(TLS_CLASS_PREFIXES)
        )
    if drops_platforms:
        findings.extend(
            f"production code contains '{selector}', but a build script drops Qt platform plugins"
            for selector in PLATFORM_SELECTORS
            if selector in strings
        )
    return findings


def main(argv=None):
    del argv
    findings = check()
    if findings:
        echo("Runtime dependency findings:")
        for finding in findings:
            echo(f"  {finding}")
        return 1
    echo(
        "Runtime dependencies, PySide6 modules and build exclusions match the imports of production code."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
