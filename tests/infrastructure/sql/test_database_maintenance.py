import unittest

from ost_visualizer.application.interfaces.i_database_maintenance import (
    DatabaseMaintenanceError,
    DatabaseMaintenanceResult,
)
from ost_visualizer.infrastructure.sql.database_maintenance import (
    SqlDatabaseMaintenance,
)
from ost_visualizer.shared.texts import (
    DATABASE_MAINTENANCE_MESSAGE_COMPACT_REPAIR_IS_NOT_AVAILABLE_FOR,
)


class SqlDatabaseMaintenanceTests(unittest.TestCase):
    def test_every_refusal_is_a_maintenance_error_with_the_shown_text(self):
        backend = SqlDatabaseMaintenance()
        calls = {
            "capture_target": lambda: backend.capture_target("sql://db"),
            "prepare": lambda: backend.prepare("sql://db", object()),
            "release_target": lambda: backend.release_target("sql://db", object()),
        }
        for name, call in calls.items():
            with self.subTest(name):
                with self.assertRaises(DatabaseMaintenanceError) as raised:
                    call()
                self.assertEqual(
                    str(raised.exception),
                    DATABASE_MAINTENANCE_MESSAGE_COMPACT_REPAIR_IS_NOT_AVAILABLE_FOR,
                )

    def test_compaction_reports_the_unavailable_reason(self):
        backend = SqlDatabaseMaintenance()
        self.assertEqual(
            backend.compact("sql://db"),
            DatabaseMaintenanceResult(
                False, DATABASE_MAINTENANCE_MESSAGE_COMPACT_REPAIR_IS_NOT_AVAILABLE_FOR
            ),
        )
        self.assertFalse(backend.is_target_current("sql://db", object()))


if __name__ == "__main__":
    unittest.main()
