from dataclasses import dataclass, replace

ANNOTATION_LAYER_NAME = "annotation"
IMAGE_LAYER_NAME = "image"
COMMENTS_LAYER_NAME = "comments"


def normalize_layer_name(name: str) -> str:
    return str(name or "").strip().lower()


def is_comments_layer_name(name: str) -> bool:
    return normalize_layer_name(name) == COMMENTS_LAYER_NAME


@dataclass
class Layer:
    uid: str
    name: str = ""
    visible: bool = True


BidLayers = dict[str, Layer]


@dataclass(frozen=True)
class LayerVisibility:
    uid: str | None
    visible: bool

    def as_tuple(self) -> tuple[str | None, bool]:
        return self.uid, self.visible


class LayerSet:
    def __init__(self, layers: BidLayers) -> None:
        self._layers = layers

    def uid_by_name(self, layer_name: str) -> str | None:
        return get_layer_uid_by_name(self._layers, layer_name)

    def is_visible(self, layer_uid: str | None) -> bool:
        return is_layer_visible(self._layers, layer_uid)

    def resolve_layer(self, layer_uid: str | None) -> LayerVisibility:
        if layer_uid is None:
            return LayerVisibility(None, True)
        normalized_uid = str(layer_uid)
        return LayerVisibility(normalized_uid, self.is_visible(normalized_uid))

    def resolve_layer_or_default(
        self, layer_uid: str | None, default_layer_name: str
    ) -> LayerVisibility:
        if layer_uid is not None:
            return self.resolve_layer(str(layer_uid))
        default_uid = self.uid_by_name(default_layer_name)
        return LayerVisibility(default_uid, self.is_visible(default_uid))

    def annotation_layer_uid(self) -> str | None:
        return self.uid_by_name(ANNOTATION_LAYER_NAME)

    def annotation_layer_visible(self) -> bool:
        return self.is_visible(self.annotation_layer_uid())


@dataclass
class BidLayer:
    uid: str
    bid_uid: str
    name: str
    show: bool
    sequence: int
    is_template: bool = False
    is_locked: bool = False


BUILT_IN_DEFAULT_LAYER_UIDS = frozenset({"1", "2", "3", "4"})


def is_locked_built_in_default_layer(layer: BidLayer) -> bool:
    return bool(
        layer.is_template
        and layer.is_locked
        and str(layer.uid) in BUILT_IN_DEFAULT_LAYER_UIDS
    )


def is_shared_template_layer(layer: BidLayer, bid_uid: str | None) -> bool:
    return bool(
        layer.is_template
        and layer.is_locked
        and str(layer.bid_uid or "") != str(bid_uid or "")
    )


def merge_layers_for_bid(layers: list[BidLayer]) -> list[BidLayer]:
    merged: dict[str, BidLayer] = {}
    for layer in sorted(
        layers, key=lambda candidate: (not candidate.is_template, candidate.sequence)
    ):
        merged[normalize_layer_name(layer.name)] = layer
    return sorted(merged.values(), key=lambda candidate: candidate.sequence)


def with_saved_layer(layers: list[BidLayer], saved: BidLayer) -> list[BidLayer]:
    def follows(layer: BidLayer) -> bool:
        same_list = (
            layer.is_template
            if saved.is_template
            else str(layer.bid_uid) == str(saved.bid_uid)
        )
        return same_list and layer.sequence >= saved.sequence

    moved = [
        replace(layer, sequence=layer.sequence + 1) if follows(layer) else layer
        for layer in layers
    ]
    return sorted([*moved, saved], key=lambda layer: layer.sequence)


def get_layer_uid_by_name(layers: BidLayers, layer_name: str) -> str | None:
    layer_name_lower = normalize_layer_name(layer_name)
    for uid, layer in layers.items():
        if normalize_layer_name(layer.name) == layer_name_lower:
            return uid
    return None


def is_layer_visible(layers: BidLayers, layer_uid: str | None) -> bool:
    if not layer_uid:
        return True
    layer = layers.get(str(layer_uid))
    if layer is None:
        return True
    return layer.visible
