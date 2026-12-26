import contextlib
import hashlib
import json
import logging
from dataclasses import replace
from pathlib import Path

from ....domain.entities.license import License
from ....domain.repositories.i_license_repository import ILicenseRepository
from ...app_paths import get_app_data_dir
from .json_repository_base import JsonRepositoryBase

_REFUSED_LICENSE_KEY = "refused_license_sha256"


class _JsonLicenseRefusalRecord(JsonRepositoryBase):
    def is_about(self, license_data: License) -> bool:
        try:
            record = self._parse_json_object(self._read_content())
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as exc:
            self._log_unreadable_record(exc)
            return False
        return record.get(_REFUSED_LICENSE_KEY) == self._fingerprint(license_data)

    def remember(self, license_data: License) -> None:
        self._save_json({_REFUSED_LICENSE_KEY: self._fingerprint(license_data)})

    def forget(self) -> None:
        with contextlib.suppress(OSError):
            self._remove_file()

    def _log_unreadable_record(self, error: Exception) -> None:
        self.logger.warning("Unable to read the license refusal: %s", error)

    @staticmethod
    def _fingerprint(license_data: License) -> str:
        contents = replace(license_data, refused_by_server=False).to_dict()
        return hashlib.sha256(json.dumps(contents).encode("utf-8")).hexdigest()


class JsonLicenseRepository(JsonRepositoryBase, ILicenseRepository):
    def __init__(
        self,
        license_path: Path | None = None,
        logger: logging.Logger | None = None,
    ):
        path = license_path or (get_app_data_dir() / "license_cache.json")
        super().__init__(path, "license cache", logger)
        self.license_path = path
        self._refusal_record = _JsonLicenseRefusalRecord(
            path.with_name("license_refusal.json"), "license refusal", logger
        )

    def load(self) -> License:
        license_data = License.from_dict(self._load_json())
        if self._refusal_record.is_about(license_data):
            license_data.refused_by_server = True
        return license_data

    def save(self, license_data: License) -> None:
        try:
            self._save_json(license_data.to_dict())
        except OSError:
            if not license_data.refused_by_server:
                raise
            self._refusal_record.remember(license_data)
        else:
            self._refusal_record.forget()

    def clear(self) -> None:
        if self._file_path.exists():
            try:
                self._file_path.unlink()
            except OSError as exc:
                self._log_delete_failure(exc)
                raise
        self._refusal_record.forget()

    def _log_delete_failure(self, error: OSError) -> None:
        self.logger.error(
            "Failed to delete license cache %s: %s", self._file_path, error
        )
