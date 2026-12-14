from dataclasses import dataclass

from .create_condition_spec_dto import CreateConditionSpec


@dataclass(frozen=True)
class AppliedChangeset:
    folder_uid: str | None = None
    created_folder: bool = False
    condition_uids: tuple[str, ...] = ()
    takeoff_uids: tuple[str, ...] = ()
    page_uid: str | None = None
    previous_scale: tuple[float, float] | None = None
    previous_positions: tuple[tuple[str, tuple[float, ...]], ...] = ()
    resulting_tokens: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class AiTakeoffWrite:
    condition_key: str
    page_uid: str
    position: tuple[float, ...]
    holes: tuple[tuple[float, ...], ...] = ()
    area_uid: str | None = None


@dataclass(frozen=True)
class AiChangesetWritePlan:
    folder_name: str
    existing_folder_uid: str | None
    conditions: tuple[tuple[str, CreateConditionSpec], ...]
    takeoffs: tuple[AiTakeoffWrite, ...]
    existing_condition_uids: tuple[str, ...] = ()


@dataclass(frozen=True)
class AiChangesetWriteResult:
    folder_uid: str | None
    created_folder: bool
    condition_uids: tuple[tuple[str, str], ...]
    takeoff_uids: tuple[str, ...]


@dataclass(frozen=True)
class AiChangesetUndoPlan:
    takeoff_uids: tuple[str, ...]
    condition_uids: tuple[str, ...]
    folder_uid: str | None = None


@dataclass(frozen=True)
class AiScaleUndoPlan:
    page_uid: str
    scale_factor1: float
    scale_factor2: float
    positions: tuple[tuple[str, tuple[float, ...]], ...]


@dataclass(frozen=True)
class AiChangesetCommit:
    committed: bool
    result: AiChangesetWriteResult | None = None
    message: str = ""
    locked: bool = False
    conflict: bool = False
