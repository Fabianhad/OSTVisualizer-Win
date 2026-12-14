import errno
import unittest

from ost_visualizer.application.interfaces.i_database_maintenance import (
    DatabaseMaintenanceError,
)
from ost_visualizer.application.utils.failure_messages import (
    maintenance_failure_message,
)
from ost_visualizer.shared.texts import (
    DATABASE_MAINTENANCE_MESSAGE_ACCESS_REPORTED_REPAIR_ERRORS_THE_ORIGINAL,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_DATABASE,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_FAILED_REASON,
    FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED,
)

DEVELOPER_DETAIL = (
    "The shared MDB connection is unusable after a cursor cleanup failed, a "
    "connection error or a failed health probe; it is closed when the outermost "
    "lease ends"
)


class MaintenanceFailureMessageTests(unittest.TestCase):
    def test_a_plain_runtime_error_shows_the_generic_text(self):
        message = maintenance_failure_message(RuntimeError(DEVELOPER_DETAIL))
        self.assertEqual(
            message,
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_DATABASE,
        )
        self.assertNotIn("MDB connection", message)

    def test_a_maintenance_error_shows_its_safe_text(self):
        error = DatabaseMaintenanceError(
            DATABASE_MAINTENANCE_MESSAGE_ACCESS_REPORTED_REPAIR_ERRORS_THE_ORIGINAL
        )
        self.assertEqual(
            maintenance_failure_message(error),
            DATABASE_MAINTENANCE_MESSAGE_ACCESS_REPORTED_REPAIR_ERRORS_THE_ORIGINAL,
        )

    def test_a_maintenance_error_without_text_shows_the_generic_text(self):
        self.assertEqual(
            maintenance_failure_message(DatabaseMaintenanceError("  ")),
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_DATABASE,
        )

    def test_a_known_file_cause_still_names_the_cause(self):
        error = PermissionError(errno.EACCES, "Access is denied", "C:/db.mdb")
        self.assertEqual(
            maintenance_failure_message(error),
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_FAILED_REASON.format(
                reason=FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
            ),
        )

    def test_the_maintenance_error_is_its_own_exception_type(self):
        self.assertEqual(DatabaseMaintenanceError.__bases__, (Exception,))
        self.assertFalse(issubclass(DatabaseMaintenanceError, RuntimeError))
        self.assertFalse(issubclass(RuntimeError, DatabaseMaintenanceError))

    def test_a_runtime_error_with_a_safe_looking_text_still_shows_the_generic_text(
        self,
    ):
        error = RuntimeError(
            DATABASE_MAINTENANCE_MESSAGE_ACCESS_REPORTED_REPAIR_ERRORS_THE_ORIGINAL
        )
        self.assertEqual(
            maintenance_failure_message(error),
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_DATABASE,
        )


if __name__ == "__main__":
    unittest.main()
