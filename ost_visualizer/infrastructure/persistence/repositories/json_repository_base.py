import codecs
import contextlib
import ctypes
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from ctypes import wintypes
from pathlib import Path
from typing import TypeVar

from ....domain.repositories.damaged_file import DamagedFileNotCopiedError
from ....shared.texts import WORKSPACE_STATE_LOG_KEPT
from ...errors import invalid_json, unable_to_read

T = TypeVar("T")

_FILE_IN_USE_WAITS_SECONDS = (0.02, 0.04, 0.08, 0.1)
_SHARED_WAITS_PERIOD_SECONDS = 2.0
_MAX_UNREADABLE_COPIES = 5
_GENERIC_WRITE = 0x40000000
_SHARE_NOTHING = 0
_OPEN_ALWAYS = 4
_DELETE_ON_CLOSE = 0x04000000


class JsonRepositoryBase:
    def __init__(
        self,
        file_path: Path,
        entity_name: str,
        logger: logging.Logger | None = None,
    ) -> None:
        self.logger = logger or logging.getLogger(__name__)
        self._file_path = file_path
        self._entity_name = entity_name

    def _load_json(self) -> dict:
        return self._parse_json(self._read_content())

    def _read_content(self) -> bytes:
        try:
            return self._file_path.read_bytes()
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise unable_to_read(self._entity_name, self._file_path) from exc

    def _parse_json(self, content: bytes) -> dict:
        try:
            return json.loads(content.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise invalid_json(self._file_path) from exc

    def _parse_json_object(self, content: bytes) -> dict:
        try:
            data = self._parse_json(content)
        except (RecursionError, UnicodeDecodeError) as exc:
            raise invalid_json(self._file_path) from exc
        if not isinstance(data, dict):
            raise invalid_json(self._file_path)
        return data

    def _save_json(self, data: dict) -> None:
        temp_path = self._new_temp_path()
        try:
            self._file_path.parent.mkdir(parents=True, exist_ok=True)
            with temp_path.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            self._replace_when_free(temp_path, self._file_path)
        except OSError as exc:
            self._log_save_failure(exc)
            raise
        finally:
            with contextlib.suppress(OSError):
                temp_path.unlink(missing_ok=True)

    def _save_json_if_absent(self, data: dict) -> bool:
        temp_path = self._new_temp_path()
        try:
            self._file_path.parent.mkdir(parents=True, exist_ok=True)
            with temp_path.open("x", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temp_path, self._file_path)
            except FileExistsError:
                return False
        except OSError as exc:
            self._log_initialize_failure(exc)
            raise
        else:
            return True
        finally:
            with contextlib.suppress(OSError):
                temp_path.unlink(missing_ok=True)

    def _keep_unreadable_copy(self, content: bytes) -> str:
        copy_path = self._unreadable_copy_path(content)
        temp_path = self._new_temp_path()
        try:
            with temp_path.open("wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            self._replace_when_free(temp_path, copy_path)
        finally:
            with contextlib.suppress(OSError):
                temp_path.unlink(missing_ok=True)
        self._remove_oldest_copies(copy_path)
        return copy_path.name

    def _unreadable_copy_path(self, content: bytes) -> Path:
        path = self._file_path
        content_hash = hashlib.sha256(content).hexdigest()[:12]
        return path.with_name(f"{path.stem}.unreadable-{content_hash}{path.suffix}")

    def _remove_oldest_copies(self, newest: Path) -> None:
        path = self._file_path
        with contextlib.suppress(OSError):
            older = [
                copy_path
                for copy_path in path.parent.glob(
                    f"{path.stem}.unreadable-*{path.suffix}"
                )
                if copy_path != newest
            ]
            older.sort(key=lambda copy_path: copy_path.stat().st_mtime, reverse=True)
            for copy_path in older[_MAX_UNREADABLE_COPIES - 1 :]:
                copy_path.unlink()

    def _replace_when_free(self, source: Path, target: Path) -> None:
        self._when_free(lambda: source.replace(target))

    def _remove_file(self) -> None:
        self._when_free(lambda: self._file_path.unlink(missing_ok=True))

    def _when_free(self, use_file: Callable[[], T]) -> T:
        waits = self._file_in_use_waits()
        while True:
            try:
                return use_file()
            except PermissionError:
                wait_seconds = next(waits, None)
                if wait_seconds is None:
                    raise
                time.sleep(wait_seconds)

    def _file_in_use_waits(self) -> Iterator[float]:
        return iter(_FILE_IN_USE_WAITS_SECONDS)

    def _log_save_failure(self, error: OSError) -> None:
        self.logger.error(
            "Failed to save %s %s: %s", self._entity_name, self._file_path, error
        )

    def _log_initialize_failure(self, error: OSError) -> None:
        self.logger.error(
            "Failed to initialize %s %s: %s",
            self._entity_name,
            self._file_path,
            error,
        )

    def _new_temp_path(self) -> Path:
        return self._file_path.with_name(
            f".{self._file_path.name}.{uuid.uuid4().hex}.tmp"
        )


class _SharedWaits:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._waits: list[tuple[float, float]] = []

    def limited(self, waits: tuple[float, ...]) -> Iterator[float]:
        limit = round(sum(waits), 3)
        for wait_seconds in waits:
            with self._lock:
                now = time.monotonic()
                self._waits = [
                    (started_at, seconds)
                    for started_at, seconds in self._waits
                    if now - started_at < _SHARED_WAITS_PERIOD_SECONDS
                ]
                waited = sum(seconds for _started_at, seconds in self._waits)
                if round(waited + wait_seconds, 3) > limit:
                    return
                self._waits.append((now, wait_seconds))
            yield wait_seconds


_SAVED_FILE_WAITS = _SharedWaits()


class _SaveLock:
    def __init__(self, path: Path) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        self._close_handle = kernel32.CloseHandle
        self._close_handle.argtypes = [wintypes.HANDLE]
        self._handle = kernel32.CreateFileW(
            str(path),
            _GENERIC_WRITE,
            _SHARE_NOTHING,
            None,
            _OPEN_ALWAYS,
            _DELETE_ON_CLOSE,
            None,
        )
        if self._handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())

    def release(self) -> None:
        self._close_handle(self._handle)


class JsonLimitedWaitsBase(JsonRepositoryBase):
    _DAMAGED_FILE_ERROR = DamagedFileNotCopiedError
    _DAMAGED_FILE_IS_LEFT_LOG = ""
    _DAMAGED_PARTS_LOG = ""
    _copied: bytes | None = None

    @contextlib.contextmanager
    def saving_alone(self) -> Iterator[None]:
        lock_path = self._file_path.with_name(f".{self._file_path.name}.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = self._when_free(lambda: _SaveLock(lock_path))
        try:
            yield
        finally:
            lock.release()

    def _read_content_when_free(self) -> bytes:
        try:
            return self._when_free(self._file_path.read_bytes)
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise unable_to_read(self._entity_name, self._file_path) from exc

    def _parse_saved(self, content: bytes) -> dict:
        return self._parse_json_object(content.removeprefix(codecs.BOM_UTF8))

    def _keep_damaged_file(self, content: bytes, reason: str, readable: object) -> None:
        if content == self._copied:
            return
        try:
            name = self._keep_copy(content)
        except OSError as exc:
            raise self._DAMAGED_FILE_ERROR(
                self._DAMAGED_FILE_IS_LEFT_LOG.format(
                    path=self._file_path, reason=reason, error=exc
                ),
                readable,
            ) from exc
        self.logger.warning(
            self._DAMAGED_PARTS_LOG,
            reason,
            WORKSPACE_STATE_LOG_KEPT.format(name=name),
        )
        self._copied = content

    def _keep_copy(self, content: bytes) -> str:
        try:
            return self._keep_unreadable_copy(content)
        except OSError:
            name = self._existing_copy(content)
            if name is None:
                raise
            return name

    def _existing_copy(self, content: bytes) -> str | None:
        copy_path = self._unreadable_copy_path(content)
        try:
            return copy_path.name if copy_path.read_bytes() == content else None
        except OSError:
            return None

    def _file_in_use_waits(self) -> Iterator[float]:
        return _SAVED_FILE_WAITS.limited(tuple(super()._file_in_use_waits()))


_SQL_JOURNAL_WAITS = _SharedWaits()


class JsonSqlJournalBase(JsonRepositoryBase):
    def _load_json_when_free(self) -> dict:
        try:
            content = self._when_free(self._file_path.read_bytes)
        except PermissionError as exc:
            raise unable_to_read(self._entity_name, self._file_path) from exc
        try:
            return self._parse_json(content)
        except RecursionError as exc:
            raise invalid_json(self._file_path) from exc

    def _file_in_use_waits(self) -> Iterator[float]:
        return _SQL_JOURNAL_WAITS.limited(tuple(super()._file_in_use_waits()))
