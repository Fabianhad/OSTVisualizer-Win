from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ....domain.entities.tower_crane_spec import (
    TowerCraneCatalog,
    TowerCraneModel,
    TowerCraneSpec,
    default_tower_crane_spec,
)
from ...errors import (
    holds_model,
    its_credit_lacks,
    its_layout_data_is_incomplete,
    there_is_no_tower_crane_kit_2,
    tower_crane_kit_has_no_credit,
)
from .tower_crane_asset import tower_crane_kit_metadata, tower_crane_parts_without_edges
from .tower_crane_layout import TowerCraneLayout, build_tower_crane_layout

logger = logging.getLogger(__name__)
TOWER_CRANE_MODELS_DIR = Path(__file__).resolve().parents[3] / "resources" / "models"
TOWER_CRANE_KIT_FILES = ("tower_crane_classic.glb", "tower_crane_liebherr.glb")
TOWER_CRANE_CREDIT_FIELDS = (
    "title",
    "author",
    "author_url",
    "source_url",
    "site",
    "license",
    "license_url",
    "modified",
)


@dataclass(frozen=True)
class TowerCraneKit:
    path: Path
    model: TowerCraneModel
    metadata: Mapping = field(compare=False, hash=False, repr=False)

    @property
    def credit(self) -> dict[str, str]:
        return dict(self.metadata["credit"])

    @property
    def parts_without_edges(self) -> tuple[str, ...]:
        return tower_crane_parts_without_edges(self.metadata)

    def read_bytes(self) -> bytes:
        return self.path.read_bytes()


def load_tower_crane_kit(path: Path) -> TowerCraneKit:
    metadata = tower_crane_kit_metadata(path.read_bytes())
    model = TowerCraneModel.from_kit_metadata(metadata)
    if path.name != f"tower_crane_{model.id}.glb":
        raise holds_model(path.name, model.id)
    credit = metadata.get("credit")
    if not isinstance(credit, Mapping):
        raise tower_crane_kit_has_no_credit(path.name)
    for credit_field in TOWER_CRANE_CREDIT_FIELDS:
        if not isinstance(credit.get(credit_field), str) or not credit[credit_field]:
            raise its_credit_lacks(path.name, credit_field)
    try:
        build_tower_crane_layout(
            default_tower_crane_spec(TowerCraneCatalog((model,))), metadata
        )
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise its_layout_data_is_incomplete(path.name, error) from error
    return TowerCraneKit(path, model, metadata)


@lru_cache(maxsize=1)
def tower_crane_kits() -> tuple[TowerCraneKit, ...]:
    kits = []
    for name in TOWER_CRANE_KIT_FILES:
        try:
            kits.append(load_tower_crane_kit(TOWER_CRANE_MODELS_DIR / name))
        except (OSError, ValueError) as error:
            logger.warning("Tower crane kit %s is unusable: %s", name, error)
    return tuple(kits)


def tower_crane_kit(model_id: str) -> TowerCraneKit | None:
    return next((kit for kit in tower_crane_kits() if kit.model.id == model_id), None)


@lru_cache(maxsize=256)
def tower_crane_layout(spec: TowerCraneSpec) -> TowerCraneLayout:
    kit = tower_crane_kit(spec.model)
    if kit is None:
        raise there_is_no_tower_crane_kit_2(spec.model)
    return build_tower_crane_layout(spec, kit.metadata)


@lru_cache(maxsize=1)
def tower_crane_catalog() -> TowerCraneCatalog:
    return TowerCraneCatalog(tuple(kit.model for kit in tower_crane_kits()))
