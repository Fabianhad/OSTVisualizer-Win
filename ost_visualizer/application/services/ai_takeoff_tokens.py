import hashlib
import json
import logging
import os
import threading
import time
import traceback
from collections.abc import Callable, Iterable
from dataclasses import asdict
from functools import partial

from ...domain.entities.ai_changeset import (
    ERROR_DRAWING_UNREADABLE,
    PAGE_DRAWING_PREFIX,
    ChangesetError,
)
from ...shared.texts import AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL

logger = logging.getLogger(__name__)
DIGEST_CLOSED = "closed"
DIGEST_MISSING = "missing"
DIGEST_NO_FILE = "no_file"
DIGEST_UNKNOWN = "unknown"
DRAWING_LOOKUP_TIMEOUT_S = 2.0
_PAGE_FIELDS = (
    "scale_factor1",
    "scale_factor2",
    "image_path",
    "page_index",
    "width_pts",
    "height_pts",
    "overlay_image_path",
)


def _digest(value) -> str:
    text = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _log_failed_read(exc: Exception) -> None:
    logger.error(
        "AI proposal tokens not read: %s\n%s",
        type(exc).__name__,
        "".join(traceback.format_tb(exc.__traceback__)),
    )


class _DrawingLookup:
    def __init__(self):
        self.done = threading.Event()
        self.signature = DIGEST_MISSING


class _DrawingLookups:
    def __init__(self):
        self._lock = threading.Lock()
        self._next: dict[str, _DrawingLookup | None] = {}

    def signatures(self, paths: Iterable[str]) -> dict[str, str]:
        lookups = self.look(paths)
        return {path: lookup.signature for path, lookup in lookups.items()}

    def look(self, paths: Iterable[str]) -> dict[str, _DrawingLookup]:
        lookups = {path: self._not_started_yet(path) for path in dict.fromkeys(paths)}
        deadline = time.monotonic() + DRAWING_LOOKUP_TIMEOUT_S
        for lookup in lookups.values():
            lookup.done.wait(max(0.0, deadline - time.monotonic()))
        return lookups

    def _not_started_yet(self, path: str) -> _DrawingLookup:
        with self._lock:
            if path in self._next:
                lookup = self._next[path] or _DrawingLookup()
                self._next[path] = lookup
                return lookup
            lookup = _DrawingLookup()
            try:
                threading.Thread(
                    target=self._look_up,
                    args=(path, lookup),
                    name="ai-drawing-lookup",
                    daemon=True,
                ).start()
            except RuntimeError as exc:
                logger.warning(
                    "AI drawing lookup could not start: %s", type(exc).__name__
                )
                lookup.done.set()
                return lookup
            self._next[path] = None
            return lookup

    def _look_up(self, path: str, lookup: _DrawingLookup | None) -> None:
        while lookup is not None:
            try:
                stat = os.stat(path)
                lookup.signature = _digest([stat.st_mtime_ns, stat.st_size])
            except (OSError, ValueError):
                lookup.signature = DIGEST_MISSING
            except Exception as exc:
                logger.warning("AI drawing lookup failed: %s", type(exc).__name__)
            answered = lookup
            with self._lock:
                lookup = self._next.pop(path)
                if lookup is not None:
                    self._next[path] = None
            answered.done.set()


class ProjectDataTokenReader:
    def __init__(self, project_data):
        self._project_data = project_data
        self._lookups = _DrawingLookups()

    def __call__(
        self, database_id: str, bid_uid: str, resources: Iterable[str]
    ) -> dict[str, str]:
        resources = tuple(resources)
        if not self._is_open(database_id, bid_uid):
            return dict.fromkeys(resources, DIGEST_CLOSED)
        drawings = tuple(
            resource
            for resource in resources
            if resource.startswith(PAGE_DRAWING_PREFIX)
        )
        tokens = {
            resource: self._token(resource)
            for resource in resources
            if resource not in drawings
        }
        return tokens | self._drawing_plan(drawings)()

    def read_or_refuse(
        self, database_id: str, bid_uid: str, resources: Iterable[str]
    ) -> dict[str, str]:
        try:
            return self(database_id, bid_uid, resources)
        except Exception as exc:
            _log_failed_read(exc)
            raise ChangesetError(
                ERROR_DRAWING_UNREADABLE,
                AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
            ) from exc

    def look_at_drawing(self, path: str) -> Callable[[], str]:
        if not path:
            return lambda: DIGEST_NO_FILE
        lookup = self._lookups.look((path,))[path]
        return lambda: lookup.signature

    def plan_drawings(
        self, database_id: str, bid_uid: str, resources: Iterable[str]
    ) -> Callable[[], dict[str, str]]:
        resources = tuple(resources)
        if not self._is_open(database_id, bid_uid):
            return partial(dict.fromkeys, resources, DIGEST_CLOSED)
        return self._drawing_plan(resources)

    def _is_open(self, database_id: str, bid_uid: str) -> bool:
        bid_ref = self._project_data.get_current_bid_ref()
        return (
            bid_ref is not None
            and str(bid_ref.file_path) == str(database_id)
            and str(bid_ref.bid_uid) == str(bid_uid)
        )

    def _drawing_plan(self, resources: tuple[str, ...]) -> Callable[[], dict[str, str]]:
        tokens = dict.fromkeys(resources, DIGEST_MISSING)
        paths = {}
        for resource in resources:
            page = self._project_data.get_page(resource.partition(":")[2])
            if page is None:
                continue
            if page.image_path:
                paths[resource] = str(page.image_path)
            else:
                tokens[resource] = DIGEST_NO_FILE
        return partial(self._look_up_drawings, tokens, paths)

    def _look_up_drawings(
        self, tokens: dict[str, str], paths: dict[str, str]
    ) -> dict[str, str]:
        signatures = self._lookups.signatures(paths.values())
        return tokens | {resource: signatures[path] for resource, path in paths.items()}

    def _token(self, resource: str) -> str:
        kind, _separator, uid = resource.partition(":")
        token_for = {
            "page": self._page_token,
            "page_takeoffs": self._page_takeoffs_token,
            "takeoff": self._takeoff_token,
            "condition_takeoffs": self._condition_takeoffs_token,
            "condition": self._condition_token,
        }.get(kind)
        if token_for is None:
            return DIGEST_UNKNOWN
        return token_for(uid)

    def _page_token(self, uid: str) -> str:
        page = self._project_data.get_page(uid)
        if page is None:
            return DIGEST_MISSING
        values = asdict(page)
        return _digest({name: values.get(name) for name in _PAGE_FIELDS})

    def _page_takeoffs_token(self, uid: str) -> str:
        takeoffs = self._project_data.get_page_takeoffs(uid)
        return _digest(
            sorted(
                (str(item.uid), str(item.condition_uid), list(item.position))
                for item in takeoffs
            )
        )

    def _takeoff_token(self, uid: str) -> str:
        for takeoff in self._project_data.get_all_takeoffs():
            if str(takeoff.uid) == uid:
                return _digest(asdict(takeoff))
        return DIGEST_MISSING

    def _condition_takeoffs_token(self, uid: str) -> str:
        return _digest(
            sorted(
                str(takeoff.uid)
                for takeoff in self._project_data.get_all_takeoffs()
                if str(takeoff.condition_uid) == uid
            )
        )

    def _condition_token(self, uid: str) -> str:
        condition = self._project_data.get_bid_conditions().get(uid)
        if condition is None:
            return DIGEST_MISSING
        return _digest(asdict(condition))
