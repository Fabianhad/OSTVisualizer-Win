import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict

DIGEST_CLOSED = "closed"
DIGEST_MISSING = "missing"
DIGEST_UNKNOWN = "unknown"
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


class ProjectDataTokenReader:
    def __init__(self, project_data):
        self._project_data = project_data

    def __call__(
        self, database_id: str, bid_uid: str, resources: Iterable[str]
    ) -> dict[str, str]:
        resources = tuple(resources)
        bid_ref = self._project_data.get_current_bid_ref()
        if (
            bid_ref is None
            or str(bid_ref.file_path) != str(database_id)
            or str(bid_ref.bid_uid) != str(bid_uid)
        ):
            return dict.fromkeys(resources, DIGEST_CLOSED)
        return {resource: self._token(resource) for resource in resources}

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
