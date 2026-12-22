import functools
import importlib
import logging
import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.database_descriptor import DatabaseDescriptor
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.services.uom_service import CALC_AREA, UOM_SQUARE_FEET
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.logging.logger_factory import LoggerFactory
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment

CHILD_ENV = "OSTV_AI_TAKEOFF_ACCESS_CHILD"
DUMP_TABLES = (
    "Bids",
    "BidPages",
    "BidConditionFolders",
    "BidConditions",
    "BidTakeoffs",
)


_DUMP_TABLES_SQL = "SELECT * FROM {table} ORDER BY [UID]"


def _access_database_creation_failed() -> AssertionError:
    return AssertionError("Access database creation failed")


def _access_child_marker_leaked(value: str) -> AssertionError:
    return AssertionError(
        f"{CHILD_ENV}={value!r} is set in the environment of this test run. It "
        "marks the process run_in_access_child starts for one Access test and "
        "must name that test; unset it and run the tests again."
    )


def in_access_child_process(testcase) -> bool:
    return os.environ.get(CHILD_ENV) == testcase.id()


@skips.requires_access
def run_in_access_child(testcase, platform: str = "offscreen") -> bool:
    marker = os.environ.get(CHILD_ENV)
    if marker == testcase.id():
        return False
    if marker is not None:
        raise _access_child_marker_leaked(marker)
    result = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-m", "unittest", testcase.id()],
        capture_output=True,
        text=True,
        timeout=600,
        env=isolated_child_environment(
            testcase, **{CHILD_ENV: testcase.id(), "QT_QPA_PLATFORM": platform}
        ),
        check=False,
    )
    testcase.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    return True


def in_access_child(test_method):
    """Run an Access test in its own Python process.
    The Access engine keeps process-level client tasks for every distinct
    database a process has opened, even after its connections are closed; after
    a few dozen generated databases (the full suite opens hundreds) a second
    concurrent connection to one file fails with "Too many client tasks". A test
    that needs concurrent connections to a generated database (a real window,
    a reader plus a writer) therefore gets a fresh process.
    """

    @functools.wraps(test_method)
    def run(testcase, *args, **kwargs):
        if run_in_access_child(testcase):
            return None
        return test_method(testcase, *args, **kwargs)

    return run


def in_native_access_child(test_method):
    """in_access_child for a test that needs the real Windows display."""

    @functools.wraps(test_method)
    def run(testcase, *args, **kwargs):
        if run_in_access_child(testcase, platform="windows"):
            return None
        return test_method(testcase, *args, **kwargs)

    return run


def seed_access_bid(path: Path, pages, image_path: str = ""):
    if not access.DatabaseCreator().create_database(Path(path), "AiTakeoff"):
        raise _access_database_creation_failed()
    connections = access.MdbConnectionManager()
    try:
        writer = access.MdbWriter(connections)
        bid_uid = writer.create_bid(
            str(path),
            None,
            {
                "job_name": "AI takeoff",
                "pages": [
                    {
                        "name": name,
                        "width": width,
                        "height": height,
                        "scale_factor1": sf1,
                        "scale_factor2": sf2,
                        "image_path": image_path,
                        "index": 1,
                    }
                    for name, width, height, sf1, sf2 in pages
                ],
            },
        )
        page_uids = sorted(
            access.MdbReader(connections).get_bid_data(str(path), bid_uid)[3]
        )
        existing = writer.insert_condition(
            str(path),
            bid_uid,
            CreateConditionSpec(
                name="Existing slab",
                condition_type=Condition.TYPE_AREA,
                thickness=6.0,
                calc_type1=CALC_AREA,
                uom1=UOM_SQUARE_FEET,
            ),
        )
        return str(bid_uid), [str(uid) for uid in page_uids], str(existing)
    finally:
        connections.close()


def dump_tables(path: Path) -> dict:
    connection = access._connect_mdb(Path(path))
    try:
        cursor = connection.cursor()
        dump = {}
        for table in DUMP_TABLES:
            cursor.execute(_DUMP_TABLES_SQL.format(table=bracketed(table)))
            columns = [column[0] for column in cursor.description]
            dump[table] = [
                dict(zip(columns, tuple(row), strict=False))
                for row in cursor.fetchall()
            ]
        return dump
    finally:
        connection.close()


@contextmanager
def configured_app(home: Path, db_path: Path, bid_uid: str):
    controller = None
    with ExitStack() as stack:
        stack.enter_context(patch.object(Path, "home", return_value=home))
        stack.enter_context(patch.object(LoggerFactory, "configure"))
        stack.enter_context(
            patch.object(
                LoggerFactory,
                "get_logger",
                return_value=logging.getLogger("test.ai_takeoff.access"),
            )
        )
        configure_application = importlib.import_module(
            "ost_visualizer.config.di_config"
        ).configure_application

        try:
            container = configure_application(log_dir=home / "logs")
            controller = container.get("app_controller")
            controller._database_descriptor_registry.register(
                DatabaseDescriptor.for_access(str(db_path))
            )
            container.get("file_loading_service").load_file(str(db_path))
            bid_ref = BidRef(str(db_path), str(bid_uid))
            container.get("load_bid_use_case").execute(bid_ref)
            yield container, bid_ref
        finally:
            if controller is not None:
                controller.cleanup()


def temporary_home():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
