import unittest
from copy import deepcopy
from unittest.mock import create_autospec

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_mdb_reader import IMdbReader
from ost_visualizer.application.services.project_read_service import ProjectReadService
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.cdn_type import CdnType
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.cover_sheet import CoverSheetData, JobStatus
from ost_visualizer.domain.entities.employee import Employee, PayClass
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.services.uom_service import (
    UOM_EACH,
    UOM_INCHES,
    UOM_LINEAR_FEET,
    UOM_LINEAR_YARDS,
    UOM_M,
    UOM_MM,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus


def _layer(uid: str, name: str, sequence: int, *, is_template: bool = True) -> BidLayer:
    return BidLayer(
        uid=uid,
        bid_uid="bid-1",
        name=name,
        show=True,
        sequence=sequence,
        is_template=is_template,
        is_locked=is_template,
    )


class ProjectReadServiceTests(unittest.TestCase):
    def setUp(self):
        self.reader = create_autospec(IMdbReader, instance=True, spec_set=True)
        self.service = ProjectReadService(self.reader)

    def test_merged_bid_layers_hide_comments_layer_from_project_ui(self):
        image = _layer("image", "Image", 0)
        default = _layer("default", "Default", 2)
        override = _layer("bid-image", "IMAGE", 4, is_template=False)
        custom = _layer("custom", "Custom", 6, is_template=False)
        source = [
            custom,
            _layer("comments", "  CoMmEnTs  ", 3),
            override,
            default,
            image,
        ]
        before = deepcopy(source)
        self.reader.get_bid_layers_for_sidebar.return_value = source
        layers = self.service.read_bid_layers("a.mdb", "bid-1")
        self.assertEqual(layers, [default, override, custom])
        for actual, expected in zip(layers, [default, override, custom], strict=False):
            self.assertIs(actual, expected)
        self.assertEqual(source, before)
        self.reader.get_bid_layers_for_sidebar.assert_called_once_with("a.mdb", "bid-1")
        self.assertEqual(len(self.reader.mock_calls), 1)

    def test_a_list_that_cannot_be_read_is_reported_to_the_user(self):
        for read, method, empty, message in (
            (
                lambda service: service.get_bid_areas("a.mdb", "7"),
                "get_bid_areas",
                [],
                "The bid areas could not be read.",
            ),
            (
                lambda service: service.get_bid_areas_to_edit("a.mdb", "7"),
                "get_area_family",
                [],
                "The bid areas could not be read.",
            ),
            (
                lambda service: service.get_employees_and_pay_classes("a.mdb"),
                "get_employees_and_pay_classes",
                ([], []),
                "The employees could not be read.",
            ),
            (
                lambda service: service.get_job_statuses("a.mdb"),
                "get_job_statuses",
                [],
                "The job statuses could not be read.",
            ),
        ):
            with self.subTest(method=method):
                notices = []
                bus = EventBus()
                bus.subscribe(
                    AppEvents.STATUS_NOTICE,
                    lambda message, notices=notices, **_options: notices.append(
                        message
                    ),
                )
                service = ProjectReadService(self.reader, event_bus=bus)
                reader_method = getattr(self.reader, method)
                reader_method.return_value = empty
                self.assertEqual(read(service), empty)
                self.assertEqual(notices, [])
                reader_method.side_effect = OSError("a.mdb is in use")
                with self.assertLogs(service.logger, "WARNING") as log:
                    self.assertIsNone(read(service))
                (record,) = log.records
                self.assertTrue(record.getMessage().startswith("Failed to load "))
                self.assertIs(record.exc_info[1], reader_method.side_effect)
                self.assertEqual(notices, [message])

    def test_the_lock_check_of_a_bid_reports_no_unreadable_list(self):
        bus = create_autospec(EventBus, instance=True)
        self.reader.get_job_statuses.side_effect = OSError("in use")
        service = ProjectReadService(self.reader, event_bus=bus)
        with self.assertLogs(service.logger, "WARNING"):
            self.assertTrue(service.is_bid_locked("a.mdb", "status"))
        bus.publish.assert_not_called()

    def test_default_layers_keep_comments_layer(self):
        expected = [_layer("image", "Image", 0), _layer("comments", "Comments", 3)]
        self.reader.get_default_layers.return_value = expected
        self.assertIs(self.service.get_default_layers("a.mdb"), expected)
        self.assertEqual([layer.name for layer in expected], ["Image", "Comments"])
        self.reader.get_default_layers.assert_called_once_with("a.mdb")

    def test_bid_lock_lookup_preserves_authoritative_status_uid(self):
        self.reader.get_job_statuses.return_value = [
            JobStatus(uid="status-unlocked", name="Duplicate", locked=False),
            JobStatus(uid="status-locked", name="Duplicate", locked=True),
        ]
        self.assertTrue(self.service.is_bid_locked("a.mdb", "status-locked"))
        self.assertFalse(self.service.is_bid_locked("a.mdb", "status-unlocked"))
        self.assertEqual(self.reader.get_job_statuses.call_count, 2)
        self.reader.get_job_statuses.assert_called_with("a.mdb")

    def test_a_bid_with_a_status_reads_as_locked_when_the_status_cannot_be_resolved(
        self,
    ):
        """Fail closed: an unknown status must never read as unlocked."""
        cases = (
            ("the status list is empty", [], None),
            (
                "the list does not contain the status",
                [JobStatus("1", "Open", locked=False)],
                None,
            ),
            ("the status read failed", None, OSError("database busy")),
        )
        for label, statuses, error in cases:
            with self.subTest(label):
                self.reader.get_job_statuses.reset_mock(side_effect=True)
                self.reader.get_job_statuses.return_value = statuses
                self.reader.get_job_statuses.side_effect = error
                with self.assertLogs(self.service.logger, "WARNING") as logs:
                    self.assertIs(self.service.is_bid_locked("a.mdb", "9"), True)
                self.assertTrue(logs.output)
                self.reader.get_job_statuses.assert_called_once_with("a.mdb")

    def test_the_unresolvable_status_warning_names_the_status_and_the_database(self):
        self.reader.get_job_statuses.return_value = []
        with self.assertLogs(self.service.logger, "WARNING") as logs:
            self.service.is_bid_locked("a.mdb", "9")
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(
            logs.records[0].getMessage(),
            "Job status '9' of a bid in a.mdb could not be resolved; "
            "treating the bid as locked",
        )

    def test_an_integer_zero_status_uid_reads_like_the_text_zero(self):
        """0 is an unknown uid, not 'no status': only None and '' mean no status."""
        for statuses in ([], [JobStatus("1", "Open", locked=False)]):
            for status_uid in (0, "0"):
                with self.subTest(status_uid=status_uid, statuses=len(statuses)):
                    self.reader.get_job_statuses.return_value = statuses
                    with self.assertLogs(self.service.logger, "WARNING") as logs:
                        self.assertIs(
                            self.service.is_bid_locked("a.mdb", status_uid), True
                        )
                    self.assertEqual(
                        logs.records[0].getMessage(),
                        f"Job status {status_uid!r} of a bid in a.mdb could not be "
                        "resolved; treating the bid as locked",
                    )

    def test_a_resolvable_zero_status_reads_its_own_locked_flag(self):
        for locked in (True, False):
            for status_uid in (0, "0"):
                with self.subTest(locked=locked, status_uid=status_uid):
                    self.reader.get_job_statuses.return_value = [
                        JobStatus("0", "Zero", locked=locked)
                    ]
                    with self.assertNoLogs(self.service.logger, "WARNING"):
                        self.assertIs(
                            self.service.is_bid_locked("a.mdb", status_uid), locked
                        )

    def test_resolvable_statuses_and_missing_statuses_read_exactly_as_before(self):
        self.reader.get_job_statuses.return_value = [
            JobStatus("7", "Open", locked=False),
            JobStatus("9", "Closed", locked=True),
        ]
        with self.assertNoLogs(self.service.logger, "WARNING"):
            self.assertIs(self.service.is_bid_locked("a.mdb", "7"), False)
            self.assertIs(self.service.is_bid_locked("a.mdb", "9"), True)
            self.assertIs(self.service.is_bid_locked("a.mdb", 9), True)
            for absent in (None, ""):
                self.assertIs(self.service.is_bid_locked("a.mdb", absent), False)

    def _reads(self):
        return [
            (
                self.service.read_cdn_types,
                self.reader.get_cdn_types,
                ("db",),
                {"1": CdnType("1", "Type")},
                None,
            ),
            (
                self.service.get_job_statuses,
                self.reader.get_job_statuses,
                ("db",),
                [JobStatus("1", "Open")],
                None,
            ),
            (
                self.service.get_cover_sheet_data,
                self.reader.get_cover_sheet_data,
                ("db", "7"),
                CoverSheetData("7", "1", "Job", "2", "Notes", "2026-09-30", "1", "J1"),
                None,
            ),
            (
                self.service.get_employee_uids_in_use,
                self.reader.get_employee_uids_in_use,
                ("db",),
                {"2"},
                set(),
            ),
            (
                self.service.get_employees_and_pay_classes,
                self.reader.get_employees_and_pay_classes,
                ("db",),
                ([Employee("2")], [PayClass("4", "Worker")]),
                None,
            ),
            (
                self.service.get_bid_areas,
                self.reader.get_bid_areas,
                ("db", "7"),
                [BidArea("5", "7", "", "Area", 0)],
                None,
            ),
            (
                self.service.get_bid_areas_to_edit,
                self.reader.get_area_family,
                ("db", "7"),
                [BidArea("5", "7", "", "Area", 0)],
                None,
            ),
            (
                self.service.get_settings_defaults,
                self.reader.get_settings_defaults,
                ("db",),
                {"MeasureBase": 1},
                None,
            ),
            (
                self.service.get_pages_with_takeoffs,
                self.reader.get_pages_with_takeoffs,
                ("db", "7"),
                {"21"},
                set(),
            ),
            (
                self.service.get_pages_with_delete_content,
                self.reader.get_pages_with_delete_content,
                ("db", "7"),
                {"22"},
                None,
            ),
        ]

    def test_layer_usage_is_forwarded_and_a_failed_read_reaches_the_caller(self):
        self.reader.get_layer_uids_in_use.return_value = {"3"}
        self.assertEqual(self.service.get_layer_uids_in_use("db", "7"), {"3"})
        self.reader.get_layer_uids_in_use.assert_called_once_with("db", "7")
        failure = RuntimeError("usage read failed")
        self.reader.get_layer_uids_in_use.side_effect = failure
        with self.assertRaises(RuntimeError) as raised:
            self.service.get_layer_uids_in_use("db", "7")
        self.assertIs(raised.exception, failure)

    def test_optional_reads_forward_exact_scope_and_preserve_typed_results(self):
        for operation, reader, arguments, expected, _fallback in self._reads():
            with self.subTest(operation=operation.__name__):
                self.reader.reset_mock()
                reader.return_value = expected
                before = deepcopy(expected)
                self.assertIs(operation(*arguments), expected)
                self.assertEqual(expected, before)
                reader.assert_called_once_with(*arguments)
                self.assertEqual(len(self.reader.mock_calls), 1)

    def test_optional_read_failures_use_documented_empty_or_unknown_results(self):
        reads = [
            *self._reads(),
            (
                self.service.get_default_layers,
                self.reader.get_default_layers,
                ("db",),
                [],
                None,
            ),
            (
                self.service.read_bid_layers,
                self.reader.get_bid_layers_for_sidebar,
                ("db", "7"),
                [],
                None,
            ),
            (
                self.service.read_bid_layers_to_edit,
                self.reader.get_bid_layers_to_edit,
                ("db", "7"),
                [],
                None,
            ),
            (
                self.service.read_job_statuses,
                self.reader.get_job_statuses,
                ("db",),
                [],
                None,
            ),
            (
                self.service.read_employees_and_pay_classes,
                self.reader.get_employees_and_pay_classes,
                ("db",),
                ([], []),
                None,
            ),
        ]
        for operation, reader, arguments, _expected, fallback in reads:
            with self.subTest(operation=operation.__name__):
                self.reader.reset_mock(side_effect=True)
                reader.side_effect = OSError("read unavailable")
                with self.assertLogs(
                    "ost_visualizer.application.services.project_read_service",
                    level="WARNING",
                ) as logs:
                    result = operation(*arguments)
                self.assertEqual(result, fallback)
                self.assertEqual(len(logs.records), 1)
                reader.assert_called_once_with(*arguments)
                self.assertEqual(len(self.reader.mock_calls), 1)
        # An empty, successful deletion-usage read is not the unknown/failure sentinel.
        self.reader.get_pages_with_delete_content.side_effect = None
        self.reader.get_pages_with_delete_content.return_value = set()
        self.assertEqual(self.service.get_pages_with_delete_content("db", "7"), set())

    def test_authoritative_family_and_master_usage_reads_propagate_failure(self):
        conditions = {"1": Condition("1")}
        folders = {"2": BidConditionFolder("2", name="Folder")}
        for operation, reader, arguments, expected in (
            (
                self.service.get_condition_family,
                self.reader.get_condition_family,
                ("db", "7"),
                (conditions, folders),
            ),
            (
                self.service.get_area_family,
                self.reader.get_area_family,
                ("db", "7"),
                [BidArea("3", "7", "", "Area", 0)],
            ),
            (
                self.service.get_master_data_uids_in_use,
                self.reader.get_master_data_uids_in_use,
                ("db", "employees"),
                {"4"},
            ),
            (
                self.service.get_condition_type_uids_in_use,
                self.reader.get_condition_type_uids_in_use,
                ("db",),
                {"1"},
            ),
        ):
            with self.subTest(operation=operation.__name__):
                self.reader.reset_mock(side_effect=True)
                reader.return_value = expected
                self.assertIs(operation(*arguments), expected)
                reader.assert_called_once_with(*arguments)
                self.reader.reset_mock()
                error = OSError("authoritative read incomplete")
                reader.side_effect = error
                with self.assertRaises(OSError) as raised:
                    operation(*arguments)
                self.assertIs(raised.exception, error)
                reader.assert_called_once_with(*arguments)
                self.assertEqual(len(self.reader.mock_calls), 1)

    def test_absent_status_skips_read_and_unknown_status_does_not_match_name(self):
        for status in (None, ""):
            self.assertIs(self.service.is_bid_locked("db", status), False)
        self.reader.get_job_statuses.assert_not_called()
        self.reader.get_job_statuses.return_value = [
            JobStatus("9", "missing", locked=True),
            JobStatus("8", "Open", locked=False),
        ]
        # The status name is not an identity: "missing" is an unknown uid, which
        # fails closed (locked) instead of matching the status called "missing".
        with self.assertLogs(self.service.logger, "WARNING"):
            self.assertIs(self.service.is_bid_locked("db", "missing"), True)
        self.assertIs(self.service.is_bid_locked("db", "9"), True)
        self.assertIs(self.service.is_bid_locked("db", "8"), False)

    def test_dimension_facade_uses_real_metric_and_imperial_formatting(self):
        self.assertEqual(self.service.display_to_inches("25.4", True), 1.0)
        self.assertEqual(self.service.display_to_inches("1' - 6\""), 18.0)
        self.assertIsNone(self.service.display_to_inches("not a dimension"))
        self.assertEqual(self.service.inches_to_display(1.0, True), "25.4")
        self.assertEqual(self.service.inches_to_display(18.0), "1' 6\"")
        self.assertEqual(self.reader.mock_calls, [])

    def test_uom_facade_preserves_calculation_and_measurement_system(self):
        self.assertEqual(self.service.get_uom_label(UOM_M), "m")
        self.assertEqual(
            self.service.get_valid_uoms_for_calc_type(1, True),
            [(UOM_M, "m"), (UOM_MM, "mm")],
        )
        self.assertEqual(
            self.service.get_valid_uoms_for_calc_type(1),
            [(UOM_LINEAR_FEET, "LF"), (UOM_LINEAR_YARDS, "LY"), (UOM_INCHES, "IN")],
        )
        self.assertEqual(
            self.service.get_valid_uoms_for_calc_type(2, True), [(UOM_EACH, "EA")]
        )
        linear = self.service.get_quantity_options_for_type(Condition.TYPE_LINEAR)
        area = self.service.get_quantity_options_for_type(Condition.TYPE_AREA)
        self.assertEqual(linear[0], (1, "Length"))
        self.assertEqual(area[0], (11, "Area"))
        self.assertEqual(self.reader.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
