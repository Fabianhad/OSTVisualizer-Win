import json
import logging
import stat
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.domain.entities.license import License
from ost_visualizer.infrastructure.persistence.repositories.json_license_repository import (
    JsonLicenseRepository,
)

LONGEST_WAIT_SECONDS = 0.5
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


def _file_in_use() -> PermissionError:
    return PermissionError("in use")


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
            {
                "expiry_date": NOW + timedelta(days=31),
                "signed_expiry_date": "2026-10-31T12:00:00+00:00",
            },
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

    def test_cancelling_a_refusal_beside_the_license_file_removes_the_record(self):
        self.refuse_while_read_only()
        self.repository.cancel_refusal()
        self.assertFalse(self.record.exists())
        self.assertEqual(self.stored(), LICENSE)
        self.repository.cancel_refusal()
        self.assertFalse(self.record.exists())

    def test_cancelling_a_refusal_inside_the_license_file_leaves_that_file_alone(self):
        self.repository.save(REFUSED)
        self.lock(self.path)
        before = self.path.read_bytes()
        self.repository.cancel_refusal()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.stored(), LICENSE)
        self.assertNotIn("LIC-TEST", self.record.read_text(encoding="utf-8"))
        with self.assertLogs(self.logger, "ERROR"):
            self.repository.save(REFUSED)
        self.assertEqual(self.stored(), REFUSED)

    def test_an_old_cancellation_never_cancels_a_later_refusal(self):
        self.repository.save(REFUSED)
        self.repository.cancel_refusal()
        self.lock(self.record)
        self.repository.save(REFUSED)
        self.assertTrue(self.record.exists())
        self.assertEqual(self.stored(), REFUSED)

    def test_a_refusal_that_cannot_be_cancelled_stays_and_is_reported(self):
        self.refuse_while_read_only()
        self.lock(self.record)
        with self.assertRaises(OSError):
            self.repository.cancel_refusal()
        self.assertEqual(self.stored(), REFUSED)

    def test_a_record_without_a_cancellation_does_not_cancel_a_refusal(self):
        self.path.write_text(json.dumps(REFUSED.to_dict()), encoding="utf-8")
        self.record.write_text("{}", encoding="utf-8")
        self.assertEqual(self.stored(), REFUSED)

    def test_a_refused_key_counts_for_a_license_with_that_key_only(self):
        for key, refused in (
            ("LIC-OTHER", False),
            ("LIC-TEST", True),
            ("LIC-THIRD", True),
        ):
            with self.subTest(key=key):
                self.repository.remember_refused_key(key)
                self.assertIs(self.stored().refused_by_server, refused)
                self.assertNotIn("LIC-", self.record.read_text(encoding="utf-8"))

    def test_a_refused_key_is_forgotten_alone(self):
        for key in ("LIC-TEST", "LIC-OTHER", "LIC-TEST"):
            self.repository.remember_refused_key(key)
        self.repository.forget_refused_key("LIC-TEST")
        self.assertFalse(self.stored().refused_by_server)
        self.assertTrue(self.record.exists())
        self.repository.forget_refused_key("LIC-OTHER")
        self.assertFalse(self.record.exists())
        self.repository.forget_refused_key("LIC-OTHER")
        self.assertFalse(self.record.exists())

    def test_a_refused_key_leaves_the_rest_of_the_record_alone(self):
        self.refuse_while_read_only()
        before = json.loads(self.record.read_bytes())
        self.repository.forget_refused_key("LIC-TEST")
        self.repository.remember_refused_key("LIC-OTHER")
        self.assertTrue(self.stored().refused_by_server)
        self.repository.forget_refused_key("LIC-OTHER")
        self.assertEqual(json.loads(self.record.read_bytes()), before)

    def test_a_damaged_list_of_refused_keys_is_ignored_and_replaced(self):
        for damaged in (5, "text", None, {"a": 1}):
            with self.subTest(damaged=damaged):
                self.record.write_text(
                    json.dumps({"refused_keys_sha256": damaged}), encoding="utf-8"
                )
                self.assertEqual(self.stored(), LICENSE)
                self.repository.forget_refused_key("LIC-TEST")
                self.repository.remember_refused_key("LIC-TEST")
                self.assertTrue(self.stored().refused_by_server)

    def test_an_empty_license_file_holds_no_license(self):
        for content in ("{}", "[]", "null", "0"):
            with self.subTest(content=content):
                self.path.write_text(content, encoding="utf-8")
                self.assertEqual(self.stored(), License())

    def test_a_deeply_nested_license_file_is_a_damaged_one(self):
        self.path.write_bytes(b"[" * 100_000)
        with self.assertRaises(ValueError):
            self.stored()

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

    def load_while_in_use(self, held, failures):
        """Another program holds one file for the first reads."""
        read_bytes = Path.read_bytes
        waits = []
        left = [failures]

        def in_use(path):
            if path == held and left[0]:
                left[0] -= 1
                raise _file_in_use()
            return read_bytes(path)

        with (
            patch.object(Path, "read_bytes", in_use),
            patch.object(time, "sleep", waits.append),
        ):
            try:
                return self.stored(), waits
            except OSError as exc:
                return exc, waits

    def test_a_license_file_that_is_in_use_for_a_moment_is_read(self):
        with self.assertNoLogs(self.logger):
            stored, waits = self.load_while_in_use(self.path, 2)
        self.assertEqual(stored, LICENSE)
        self.assertEqual(len(waits), 2)

    def test_a_license_file_that_stays_in_use_is_reported_after_a_short_wait(self):
        error, waits = self.load_while_in_use(self.path, 100)
        self.assertIsInstance(error, OSError)
        self.assertIn("Unable to read license cache", str(error))
        self.assertTrue(0 < sum(waits) < LONGEST_WAIT_SECONDS)

    def test_a_refusal_that_is_in_use_for_a_moment_still_counts(self):
        self.refuse_while_read_only()
        with self.assertNoLogs(self.logger):
            stored, waits = self.load_while_in_use(self.record, 2)
        self.assertEqual(stored, REFUSED)
        self.assertEqual(len(waits), 2)

    def test_a_refusal_that_stays_in_use_is_logged_and_ignored(self):
        self.refuse_while_read_only()
        with self.assertLogs(self.logger, "WARNING") as logs:
            stored, waits = self.load_while_in_use(self.record, 100)
        self.assertEqual(stored, LICENSE)
        self.assertEqual(len(logs.output), 1)
        self.assertTrue(0 < sum(waits) < LONGEST_WAIT_SECONDS)

    def test_a_missing_file_is_not_waited_for(self):
        self.path.unlink()
        with patch.object(time, "sleep") as sleep:
            with self.assertRaises(FileNotFoundError):
                self.stored()
            self.repository.save(LICENSE)
            self.assertEqual(self.stored(), LICENSE)
        sleep.assert_not_called()

    def test_a_refusal_counts_for_a_signed_date_without_a_time_zone(self):
        self.repository.save(replace(LICENSE, signed_expiry_date="2026-10-30T12:00:00"))
        stored = self.stored()
        self.assertEqual(stored.expiry_date, LICENSE.expiry_date)
        self.lock(self.path)
        with self.assertLogs(self.logger, "ERROR"):
            self.repository.save(
                replace(
                    LICENSE,
                    signed_expiry_date="2026-10-30T12:00:00",
                    refused_by_server=True,
                )
            )
        self.assertTrue(self.stored().refused_by_server)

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
