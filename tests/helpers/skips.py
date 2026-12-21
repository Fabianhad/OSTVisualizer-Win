"""Every reason a test may be skipped, and the only ways to skip one.

Static conditions (an opt-in variable, the platform, an installed tool) are
decided with a named decorator on the class or the test. ``skip_now`` is kept
for conditions that only show while the test runs, and accepts only the
reasons in ``RUNTIME_REASONS``. ``tests/architecture/test_skip_rules.py``
enforces both rules and the wording below.
"""

from __future__ import annotations

import functools
import importlib
import importlib.util
import os
import shutil
import sys
import unittest
from pathlib import Path

from PySide6 import QtGui, QtWidgets

SLOW_TESTS = (
    "Requires OSTV_SLOW_TESTS=1: the full-size scenarios take about 20 seconds "
    "each; set it to run them."
)
SQL_INTEGRATION = (
    "Requires OSTV_SQL_INTEGRATION=1 and OSTV_SQL_DESTRUCTIVE_TESTS=1 with the "
    "OSTV_SQL_TEST_* connection variables: set them to run the live SQL tests "
    "against a disposable local server (tests/README.md, Optional switches)."
)
SQL_CLIENT_INTEGRATION = (
    "Requires OSTV_SQL_CLIENT_INTEGRATION=1 and OSTV_SQL_DESTRUCTIVE_TESTS=1 with "
    ".secrets/sql-development.json: set them to run the client environment tests."
)
SQL_LIFECYCLE = (
    "Requires Windows with OSTV_SQL_LIFECYCLE_TESTS=1, OSTV_SQL_DESTRUCTIVE_TESTS=1 "
    "and OSTV_SQL_DISPOSABLE_MACHINE=1 in an elevated shell: set them on a "
    "disposable machine to run the whole-instance lifecycle tests."
)
SQL_DANGLING_STATUS_FORBIDDEN = (
    "Requires a SQL schema that accepts a dangling job status: this server's "
    "foreign key refuses it, so the case cannot occur there."
)
POSIX_ROOT = (
    "Requires a POSIX system and a root account (real 0600/0700 root-owned "
    "files): run it as root on the Linux deployment host."
)
WINDOWS = (
    "Requires Windows: the behavior under test exists only there; run it on Windows."
)
NATIVE_WINDOWS_QT = (
    "Requires the native Windows Qt platform: set QT_QPA_PLATFORM=windows to run "
    "it (it opens windows, and the cursor tests move the mouse)."
)
NODE = "Requires Node.js on PATH: install Node.js to run the viewer script tests."
RUFF = (
    "Requires ruff installed on PATH or as a module of the Python running the "
    "tests: install it with python -m pip install ruff to run the lint and "
    "format guard."
)
POWERSHELL = "Requires Windows PowerShell (powershell.exe) on PATH: run it on Windows."
ACCESS = (
    "Requires the Microsoft Access ODBC driver and pywin32 (ADOX/DAO): install the "
    "Access Database Engine to run the real Access tests."
)
ACCESS_DRIVER = (
    "Requires the Microsoft Access ODBC driver: install the Access Database "
    "Engine to run the real Access tests."
)
ACCESS_DAO = (
    "Requires the Access DAO engine (DAO.DBEngine.120) to start: install or "
    "repair the Access Database Engine to run it."
)
ACCESS_BUSY = (
    "Requires a free Access ODBC client slot: the driver answered 'Too many "
    "client tasks'; run the test again."
)
REFERENCE_MDB = (
    "Requires OSTV_REFERENCE_MDB naming a copy of a real OST database: set it to "
    "check a real schema (never point it at a database in use)."
)
WIX_TOOLSET = (
    "Requires WiX Toolset 6 (wix on PATH with the WixToolset.UI.wixext extension "
    "in the user's extension cache) and Python's msilib: install them "
    "(tests/README.md, Optional switches) to build and read a test package."
)
TOWER_CRANE_SOURCE = (
    "Requires the downloaded tower crane source models (assets/models/README.md): "
    "download them to run the source checks."
)
S100_PDF = (
    "Requires OSTV_S100_PDF naming a licensed S-100 sheet (with OSTV_S100_SCALE "
    "and OSTV_S100_PAGE): set it to run the real-sheet checks."
)
S100_SEEDS = (
    "Requires OSTV_S100_SEEDS and OSTV_S100_HAND_SF with one hand area per seed: "
    "set them to check the hand-measured areas."
)
S100_LEAK_SEED = (
    "Requires OSTV_S100_LEAK_SEED (and optionally OSTV_S100_LEAK_ARGS): set it to "
    "check the leak case."
)
S101_PDF = (
    "Requires OSTV_S101_PDF naming a licensed S101 sheet (with OSTV_S101_SCALE "
    "and OSTV_S101_PAGE): set it to run the real-sheet check."
)
PRESENTATION_CORPUS = (
    "Requires OSTV_PRESENTATION_CORPUS_DIR or tests/presentation_corpus with "
    "local corpus files: set or create it to check the local corpus."
)
ADMIN_SHARE = (
    "Requires the local administrative share (\\\\localhost\\C$): enable it to "
    "check the UNC path forms."
)
NATIVE_BUILD_CURRENT = (
    "Requires a native build newer than its C++ sources: rebuild ost_pdf and "
    "ost_pdf_writer (AGENTS.md, C++ extensions) and run it again."
)

REASONS = frozenset(
    value
    for name, value in dict(globals()).items()
    if name.isupper() and isinstance(value, str)
)
RUNTIME_REASONS = frozenset(
    {
        SQL_DANGLING_STATUS_FORBIDDEN,
        ACCESS_DAO,
        ACCESS_BUSY,
        ADMIN_SHARE,
        NATIVE_BUILD_CURRENT,
    }
)

SWITCHES = (
    ("OSTV_SLOW_TESTS", SLOW_TESTS),
    ("OSTV_SQL_INTEGRATION", SQL_INTEGRATION),
    ("OSTV_SQL_CLIENT_INTEGRATION", SQL_CLIENT_INTEGRATION),
    ("OSTV_SQL_LIFECYCLE_TESTS", SQL_LIFECYCLE),
    ("QT_QPA_PLATFORM=windows", NATIVE_WINDOWS_QT),
    ("OSTV_REFERENCE_MDB", REFERENCE_MDB),
    ("OSTV_S100_PDF", S100_PDF),
    ("OSTV_S101_PDF", S101_PDF),
    ("OSTV_PRESENTATION_CORPUS_DIR", PRESENTATION_CORPUS),
)


def _not_a_runtime_skip_reason(reason) -> ValueError:
    return ValueError(f"not a runtime skip reason: {reason!r}")


def _not_a_skip_reason(reason) -> ValueError:
    return ValueError(f"not a skip reason: {reason!r}")


def skip_now(reason: str) -> None:
    if reason not in RUNTIME_REASONS:
        raise _not_a_runtime_skip_reason(reason)
    raise unittest.SkipTest(reason)


def unless(condition, reason: str):
    if reason not in REASONS:
        raise _not_a_skip_reason(reason)
    if not callable(condition):
        return unittest.skipUnless(bool(condition), reason)

    def decorate(target):
        if isinstance(target, type):
            original = target.__dict__.get("setUpClass")

            def set_up_class(cls):
                if not condition():
                    raise unittest.SkipTest(reason)
                if original is not None:
                    original.__func__(cls)
                else:
                    super(target, cls).setUpClass()

            target.setUpClass = classmethod(set_up_class)
            return target

        @functools.wraps(target)
        def run(*args, **kwargs):
            if not condition():
                raise unittest.SkipTest(reason)
            return target(*args, **kwargs)

        return run

    return decorate


def _environment_flag(name: str) -> bool:
    return os.environ.get(name) == "1"


def _native_windows_qt() -> bool:

    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return QtGui.QGuiApplication.platformName() == "windows"


def _access() -> bool:
    _access_available = importlib.import_module(
        "tests.helpers.mdb.schema_support"
    )._access_available

    return _access_available()


def _access_driver() -> bool:
    _access_driver_available = importlib.import_module(
        "tests.helpers.mdb.import_export_support"
    )._access_driver_available

    return _access_driver_available()


def _posix_root() -> bool:
    return os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0


def ruff_command() -> tuple[str, ...] | None:
    executable = shutil.which("ruff")
    if executable is not None:
        return (executable,)
    if importlib.util.find_spec("ruff") is not None:
        return (sys.executable, "-m", "ruff")
    return None


requires_slow_tests = unless(bool(os.environ.get("OSTV_SLOW_TESTS")), SLOW_TESTS)
requires_sql_integration = unless(
    _environment_flag("OSTV_SQL_INTEGRATION")
    and _environment_flag("OSTV_SQL_DESTRUCTIVE_TESTS"),
    SQL_INTEGRATION,
)
requires_sql_client_integration = unless(
    _environment_flag("OSTV_SQL_CLIENT_INTEGRATION")
    and _environment_flag("OSTV_SQL_DESTRUCTIVE_TESTS"),
    SQL_CLIENT_INTEGRATION,
)
requires_sql_lifecycle = unless(
    os.name == "nt"
    and all(
        _environment_flag(name)
        for name in (
            "OSTV_SQL_LIFECYCLE_TESTS",
            "OSTV_SQL_DESTRUCTIVE_TESTS",
            "OSTV_SQL_DISPOSABLE_MACHINE",
        )
    ),
    SQL_LIFECYCLE,
)
requires_posix_root = unless(_posix_root(), POSIX_ROOT)
requires_windows = unless(sys.platform == "win32", WINDOWS)
requires_native_windows_qt = unless(_native_windows_qt, NATIVE_WINDOWS_QT)
requires_node = unless(shutil.which("node") is not None, NODE)
requires_ruff = unless(ruff_command() is not None, RUFF)
requires_powershell = unless(shutil.which("powershell.exe") is not None, POWERSHELL)
requires_access = unless(_access, ACCESS)
requires_access_driver = unless(_access_driver, ACCESS_DRIVER)
requires_reference_mdb = unless(
    bool(os.environ.get("OSTV_REFERENCE_MDB", "").strip()), REFERENCE_MDB
)
requires_s100_pdf = unless(bool(os.environ.get("OSTV_S100_PDF")), S100_PDF)
requires_s100_seeds = unless(
    bool(os.environ.get("OSTV_S100_SEEDS"))
    and bool(os.environ.get("OSTV_S100_HAND_SF")),
    S100_SEEDS,
)
requires_s100_leak_seed = unless(
    bool(os.environ.get("OSTV_S100_LEAK_SEED")), S100_LEAK_SEED
)
requires_s101_pdf = unless(bool(os.environ.get("OSTV_S101_PDF")), S101_PDF)


def reference_mdb_path() -> Path:
    return Path(os.environ["OSTV_REFERENCE_MDB"].strip())
