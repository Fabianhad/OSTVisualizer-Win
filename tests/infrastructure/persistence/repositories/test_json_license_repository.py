import logging
import stat
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.domain.entities.license import License
from ost_visualizer.infrastructure.persistence.repositories.json_license_repository import (
    JsonLicenseRepository,
)

NOW = datetime(2026, 9, 30, 12, tzinfo=UTC)
LICENSE = License(
    license_key="LIC-TEST",
    expiry_date=NOW + timedelta(days=30),
    signature="signed",
    hwid="v1:" + "A" * 64,
    hwid_version="v1",
    last_validated=NOW,
    signed_expiry_date="2026-10-30T12:00:00+00:00",
)
REFUSED = replace(LICENSE, refused_by_server=True)


class JsonLicenseRepositoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "license_cache.json"
        self.record = Path(folder.name) / "license_refusal.json"
        self.logger = logging.getLogger("tests.json_license_repository")
        self.repository = JsonLicenseRepository(self.path, self.logger)
        self.repository.save(LICENSE)

    def lock(self, path):
        path.chmod(stat.S_IREAD)
        self.addCleanup(lambda: path.exists() and path.chmod(stat.S_IWRITE))

    def refuse_while_read_only(self):
        self.lock(self.path)
        with self.assertLogs(self.logger, "ERROR"):
            self.repository.save(REFUSED)

    def stored(self):
        return JsonLicenseRepository(self.path, self.logger).load()

    def test_a_license_without_a_refusal_is_read_without_a_log_entry(self):
        with self.assertNoLogs(self.logger):
            self.assertEqual(self.stored(), LICENSE)

    def test_the_license_is_kept_in_the_settings_folder_by_default(self):
        with patch(
            "ost_visualizer.infrastructure.persistence.repositories."
            "json_license_repository.get_app_data_dir",
            return_value=self.path.parent,
        ):
            repository = JsonLicenseRepository(logger=self.logger)
        self.assertEqual(repository.license_path, self.path)
        self.assertEqual(repository.load(), LICENSE)

    def test_a_refusal_goes_into_the_license_file_when_it_can_be_written(self):
        self.repository.save(REFUSED)
        self.assertEqual(self.stored(), REFUSED)
        self.assertFalse(self.record.exists())

    def test_a_refusal_is_kept_beside_a_license_file_that_cannot_be_written(self):
        self.refuse_while_read_only()
        self.assertEqual(self.stored(), REFUSED)
        self.assertNotIn("LIC-TEST", self.record.read_text(encoding="utf-8"))

    def test_a_license_that_was_not_refused_still_reports_a_failed_save(self):
        self.lock(self.path)
        with self.assertLogs(self.logger, "ERROR"), self.assertRaises(OSError):
            self.repository.save(replace(LICENSE, signature="other"))
        self.assertFalse(self.record.exists())
        self.assertEqual(self.stored(), LICENSE)

    def test_the_failed_save_is_reported_when_the_refusal_cannot_be_kept_either(self):
        with (
            patch.object(Path, "replace", side_effect=OSError("disk full")),
            self.assertLogs(self.logger, "ERROR") as logs,
            self.assertRaises(OSError),
        ):
            self.repository.save(REFUSED)
        self.assertEqual(len(logs.output), 2)
        self.assertNotIn("LIC-TEST", "\n".join(logs.output))
        self.assertEqual(self.stored(), LICENSE)

    def test_the_record_is_only_about_the_license_that_was_refused(self):
        self.refuse_while_read_only()
        self.path.chmod(stat.S_IWRITE)
        record = self.record.read_bytes()
        for change in (
            {"license_key": "LIC-OTHER"},
            {"hwid": "v1:" + "B" * 64},
            {"last_validated": NOW + timedelta(seconds=1)},
            {"expiry_date": NOW + timedelta(days=31)},
            {"signed_expiry_date": "2027-10-30T12:00:00+00:00"},
            {"signature": "signed again"},
            {"hwid_version": "v2"},
        ):
            with self.subTest(change=change):
                other = replace(LICENSE, **change)
                self.repository.save(other)
                self.assertFalse(self.record.exists())
                self.record.write_bytes(record)
                self.assertEqual(self.stored(), other)

    def test_a_renewed_license_with_the_same_key_and_machine_is_not_refused(self):
        self.refuse_while_read_only()
        self.path.chmod(stat.S_IWRITE)
        record = self.record.read_bytes()
        renewed = replace(
            LICENSE,
            expiry_date=NOW + timedelta(days=395),
            signed_expiry_date="2027-10-30T12:00:00+00:00",
            signature="signed again",
        )
        self.repository.save(renewed)
        self.record.write_bytes(record)
        self.assertEqual(self.stored(), renewed)

    def test_a_record_that_cannot_be_removed_does_not_stop_a_new_license(self):
        self.refuse_while_read_only()
        self.path.chmod(stat.S_IWRITE)
        self.lock(self.record)
        confirmed = replace(LICENSE, last_validated=NOW + timedelta(hours=1))
        self.repository.save(confirmed)
        self.assertTrue(self.record.exists())
        self.assertEqual(self.stored(), confirmed)

    def test_a_damaged_record_is_logged_and_ignored(self):
        for content in (b"", b"[1]", b"\xff", b"[" * 100_000, b"{}"):
            with self.subTest(content=content[:10]):
                self.record.write_bytes(content)
                if content == b"{}":
                    with self.assertNoLogs(self.logger):
                        self.assertEqual(self.stored(), LICENSE)
                else:
                    with self.assertLogs(self.logger, "WARNING") as logs:
                        self.assertEqual(self.stored(), LICENSE)
                    self.assertEqual(len(logs.output), 1)

    def test_removing_the_license_removes_the_record(self):
        self.refuse_while_read_only()
        self.path.chmod(stat.S_IWRITE)
        self.repository.clear()
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.record.write_text("{}", encoding="utf-8")
        self.repository.clear()
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_a_license_file_that_cannot_be_removed_is_not_refused_by_that(self):
        self.lock(self.path)
        with self.assertLogs(self.logger, "ERROR"), self.assertRaises(PermissionError):
            self.repository.clear()
        self.assertFalse(self.record.exists())
        self.assertEqual(self.stored(), LICENSE)

    def test_an_unreadable_license_file_that_cannot_be_removed_needs_no_record(self):
        self.path.write_text("not json", encoding="utf-8")
        self.lock(self.path)
        with self.assertLogs(self.logger, "ERROR"), self.assertRaises(PermissionError):
            self.repository.clear()
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    unittest.main()
