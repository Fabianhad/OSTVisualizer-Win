import contextlib
import importlib
import json
import re
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from ...application.dtos.ai_takeoff_audit_dtos import AuditEntry
from ..errors import audit_folder_not_restricted, invalid_audit_key

AUDIT_MAX_BYTES = 10 * 1024 * 1024
AUDIT_KEEP_FILES = 5
AUDIT_RETENTION_DAYS = 365
AUDIT_TEXT_MAX_CHARS = 200
UNKEYED_AUDIT_NAME = "unkeyed"
_KEY_PATTERN = re.compile(r"[0-9a-f]{32}")
_BIDI_FORMATTING = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def _clean(value) -> str:
    kept = []
    for character in str(value or ""):
        if character in "\t\n\r\x0b\x0c":
            kept.append(" ")
        elif unicodedata.category(character) == "Cs":
            kept.append("\ufffd")
        elif (
            character not in _BIDI_FORMATTING
            and unicodedata.category(character) != "Cc"
        ):
            kept.append(character)
    return "".join(kept)[:AUDIT_TEXT_MAX_CHARS]


def restrict_to_current_user(path: Path) -> None:
    ntsecuritycon = importlib.import_module("ntsecuritycon")
    win32api = importlib.import_module("win32api")
    win32con = importlib.import_module("win32con")
    win32security = importlib.import_module("win32security")

    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
    )
    user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAceEx(
        win32security.ACL_REVISION,
        win32security.OBJECT_INHERIT_ACE | win32security.CONTAINER_INHERIT_ACE,
        ntsecuritycon.FILE_ALL_ACCESS,
        user,
    )
    win32security.SetNamedSecurityInfo(
        str(path),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION
        | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None,
        None,
        dacl,
        None,
    )


class AiTakeoffAuditLog:
    def __init__(
        self,
        directory: Path,
        clock: Callable[[], float] = time.time,
        max_bytes: int = AUDIT_MAX_BYTES,
        keep_files: int = AUDIT_KEEP_FILES,
        retention_days: int = AUDIT_RETENTION_DAYS,
        secure_directory: Callable[[Path], None] = restrict_to_current_user,
    ):
        self._directory = Path(directory)
        self._clock = clock
        self._max_bytes = int(max_bytes)
        self._keep_files = int(keep_files)
        self._retention_seconds = float(retention_days) * 86400.0
        self._secure_directory = secure_directory
        self._lock = threading.Lock()

    def record(self, bid_key: str | None, entry: AuditEntry) -> None:
        name = UNKEYED_AUDIT_NAME if bid_key is None else str(bid_key)
        if name != UNKEYED_AUDIT_NAME and not _KEY_PATTERN.fullmatch(name):
            raise invalid_audit_key()
        now = float(self._clock())
        line = (
            json.dumps(
                {
                    "time": datetime.fromtimestamp(now, UTC).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                    "event": _clean(entry.event),
                    "tool": _clean(entry.tool),
                    "input_hash": _clean(entry.input_hash),
                    "changeset_id": _clean(entry.changeset_id),
                    "summary": _clean(entry.summary),
                    "approver": _clean(entry.approver),
                    "outcome": _clean(entry.outcome),
                    "assumption_ids": [_clean(item) for item in entry.assumption_ids],
                },
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
        with self._lock:
            if not self._directory.exists():
                self._create_directory()
            current = self._directory / f"{name}.jsonl"
            if (
                current.exists()
                and current.stat().st_size + len(line) > self._max_bytes
            ):
                with contextlib.suppress(OSError):
                    self._rotate(name)
            with current.open("ab") as handle:
                handle.write(line)
            self._prune(name, now)

    def _create_directory(self) -> None:
        self._directory.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._directory.with_name(
            f".{self._directory.name}.{uuid.uuid4().hex}.tmp"
        )
        temporary.mkdir()
        try:
            self._restrict(temporary)
            temporary.rename(self._directory)
        except OSError:
            with contextlib.suppress(OSError):
                temporary.rmdir()
            if not self._directory.exists():
                raise

    def _restrict(self, path: Path) -> None:
        try:
            self._secure_directory(path)
        except Exception as exc:
            raise audit_folder_not_restricted() from exc

    def _files(self, name: str) -> list[Path]:
        kept = [f".{index}" for index in range(1, self._keep_files)]
        return [
            self._directory / f"{name}{part}.jsonl" for part in ["", *kept, ".dropped"]
        ]

    def _rotate(self, name: str) -> None:
        files = self._files(name)
        *_, oldest, dropped = files
        free = next(
            (index for index, path in enumerate(files) if not path.exists()),
            len(files) - 1,
        )
        if files[free] == dropped:
            dropped.unlink(missing_ok=True)
        moved = []
        try:
            for index in range(free, 0, -1):
                files[index - 1].rename(files[index])
                moved.append(index)
        except OSError:
            with contextlib.suppress(OSError):
                for index in reversed(moved):
                    files[index].rename(files[index - 1])
            raise
        if dropped.exists():
            dropped.unlink()
        elif files[free] != oldest:
            oldest.unlink(missing_ok=True)

    def _prune(self, name: str, now: float) -> None:
        for path in self._files(name)[1:]:
            with contextlib.suppress(OSError):
                if now - path.stat().st_mtime > self._retention_seconds:
                    path.unlink()
