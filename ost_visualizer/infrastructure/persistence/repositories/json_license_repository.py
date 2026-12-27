import contextlib
import hashlib
import json
import logging
import uuid
from dataclasses import replace
from pathlib import Path

from ....domain.entities.license import License
from ....domain.repositories.i_license_repository import ILicenseRepository
from ...app_paths import get_app_data_dir
from ...errors import invalid_json
from .json_repository_base import JsonRepositoryBase

_REFUSED_LICENSE_KEY = "refused_license_sha256"
_CANCELLED_REFUSAL_KEY = "cancelled_refusal_id"
_REFUSAL_ID_KEY = "refusal_id"
_REFUSED_KEYS_KEY = "refused_keys_sha256"


class _JsonLicenseFileBase(JsonRepositoryBase):
    def _read_content(self) -> bytes:
        with contextlib.suppress(PermissionError):
            return self._when_free(self._file_path.read_bytes)
        return super()._read_content()


class _JsonLicenseRefusalRecord(_JsonLicenseFileBase):
    def is_refused(self, license_data: License, refusal_id: str | None) -> bool:
        record = self._read_record()
        if record.get(_REFUSED_LICENSE_KEY) == self._fingerprint(license_data):
            return True
        if self._key_fingerprint(license_data.license_key) in self._keys(record):
            return True
        if not license_data.refused_by_server:
            return False
        return refusal_id is None or record.get(_CANCELLED_REFUSAL_KEY) != refusal_id

    def remember(self, license_data: License) -> None:
        self._save_json({_REFUSED_LICENSE_KEY: self._fingerprint(license_data)})

    def remember_key(self, license_key: str) -> None:
        record = self._read_record()
        fingerprint = self._key_fingerprint(license_key)
        keys = [key for key in self._keys(record) if key != fingerprint]
        self._save_json({**record, _REFUSED_KEYS_KEY: [*keys, fingerprint]})

    def forget_key(self, license_key: str) -> None:
        record = self._read_record()
        keys = self._keys(record)
        fingerprint = self._key_fingerprint(license_key)
        if fingerprint not in keys:
            return
        keys.remove(fingerprint)
        if not keys:
            del record[_REFUSED_KEYS_KEY]
        if record:
            self._save_json(record)
        else:
            self._remove_file()

    def cancel(self, refusal_id: str | None) -> None:
        if refusal_id is None:
            self._remove_file()
        else:
            self._save_json({_CANCELLED_REFUSAL_KEY: refusal_id})

    def forget(self) -> None:
        with contextlib.suppress(OSError):
            self._remove_file()

    def _read_record(self) -> dict:
        try:
            return self._parse_json_object(self._read_content())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            self._log_unreadable_record(exc)
            return {}

    def _log_unreadable_record(self, error: Exception) -> None:
        self.logger.warning("Unable to read the license refusal: %s", error)

    @staticmethod
    def _keys(record: dict) -> list:
        keys = record.get(_REFUSED_KEYS_KEY)
        return keys if isinstance(keys, list) else []

    @staticmethod
    def _key_fingerprint(license_key: str | None) -> str:
        return hashlib.sha256(json.dumps(license_key).encode("utf-8")).hexdigest()

    @staticmethod
    def _fingerprint(license_data: License) -> str:
        contents = replace(license_data, refused_by_server=False).to_dict()
        return hashlib.sha256(json.dumps(contents).encode("utf-8")).hexdigest()


class JsonLicenseRepository(_JsonLicenseFileBase, ILicenseRepository):
    def __init__(
        self,
        license_path: Path | None = None,
        logger: logging.Logger | None = None,
    ):
        path = license_path or (get_app_data_dir() / "license_cache.json")
        super().__init__(path, "license cache", logger)
        self.license_path = path
        self._stored_refusal_id: str | None = None
        self._refusal_record = _JsonLicenseRefusalRecord(
            path.with_name("license_refusal.json"), "license refusal", logger
        )

    def load(self) -> License:
        contents = self._load_contents()
        license_data = License.from_dict(contents)
        self._stored_refusal_id = contents.get(_REFUSAL_ID_KEY) if contents else None
        license_data.refused_by_server = self._refusal_record.is_refused(
            license_data, self._stored_refusal_id
        )
        return license_data

    def _load_contents(self) -> dict:
        try:
            return self._load_json()
        except RecursionError as exc:
            raise invalid_json(self._file_path) from exc

    def save(self, license_data: License) -> None:
        contents = license_data.to_dict()
        if license_data.refused_by_server:
            contents[_REFUSAL_ID_KEY] = uuid.uuid4().hex
        try:
            self._save_json(contents)
        except OSError:
            if not license_data.refused_by_server:
                raise
            self._refusal_record.remember(license_data)
        else:
            self._stored_refusal_id = contents.get(_REFUSAL_ID_KEY)
            self._refusal_record.forget()

    def clear(self) -> None:
        if self._file_path.exists():
            try:
                self._file_path.unlink()
            except OSError as exc:
                self._log_delete_failure(exc)
                raise
        self._refusal_record.forget()

    def cancel_refusal(self) -> None:
        self._refusal_record.cancel(self._stored_refusal_id)

    def remember_refused_key(self, license_key: str) -> None:
        self._refusal_record.remember_key(license_key)

    def forget_refused_key(self, license_key: str) -> None:
        self._refusal_record.forget_key(license_key)

    def _log_delete_failure(self, error: OSError) -> None:
        self.logger.error(
            "Failed to delete license cache %s: %s", self._file_path, error
        )
