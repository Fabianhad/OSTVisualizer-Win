from dataclasses import dataclass
from enum import Enum


class ImportStatus(Enum):
    SUCCESS = "success"
    NO_BID = "no_bid"
    INVALID_TAKEOFFS = "invalid_takeoffs"
    DAMAGED = "damaged"
    UNEXPECTED = "unexpected"


@dataclass(frozen=True)
class ImportResult:
    status: ImportStatus
    message: str = ""

    def __bool__(self) -> bool:
        return self.status is ImportStatus.SUCCESS


IMPORT_SUCCEEDED = ImportResult(ImportStatus.SUCCESS)
IMPORT_FAILED_UNEXPECTEDLY = ImportResult(ImportStatus.UNEXPECTED)
