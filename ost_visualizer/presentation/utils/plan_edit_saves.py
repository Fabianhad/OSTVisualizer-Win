import itertools
import weakref
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import NamedTuple

from ...application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ...domain.entities.annotation import (
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_TEXT,
    hex_color_to_int,
    int_color_to_hex,
)
from ...domain.entities.overlay import overlay_units_per_sheet_inch
from ...domain.entities.takeoff import Takeoff
from ...domain.services.page_scale_transform import (
    PageScale,
    rescale_annotation_position_between_page_scales,
    rescale_position_between_page_scales,
)


class PlanChangeRestore(NamedTuple):
    apply: Callable[[list], None]
    changes: list


class PlanItem(NamedTuple):
    loaded: object = None
    edited_in_place: bool = False
    scale: PageScale | None = None
    drawn: PageScale | None = None


PlanItems = Callable[[Iterable[tuple]], dict[tuple, PlanItem]]


class ClosedPlan:
    @staticmethod
    def find_annotation_keys_by_uid_type(_identities: set) -> set[str]:
        return set()

    @staticmethod
    def drawn_scale_fits(_page) -> bool:
        return False


def no_plan_items(keys: Iterable[tuple]) -> dict[tuple, PlanItem]:
    return dict.fromkeys(keys, PlanItem())


class PlanEditSave(NamedTuple):
    answer: Callable[[bool], dict[str, list[tuple]]]
    finish: Callable[[bool, PlanItems], dict[str, list[tuple]]]


@dataclass
class _StoredValue:
    item: Callable[[], object]
    value: object
    scale: PageScale | None
    save: int = -1
    refused: bool = False
    waiting: weakref.WeakSet = field(default_factory=weakref.WeakSet)


TAKEOFF_LABEL_KINDS = ("display_dimension", "display_name")
_LETTERED_TYPES = (ANNOTATION_TYPE_TEXT, ANNOTATION_TYPE_DIMENSION)
_SAVE_NUMBERS = itertools.count()
_StoredValues = weakref.WeakValueDictionary[Hashable, _StoredValue]
_LOADED_VALUES = _StoredValues()


def takeoff_label_kind(properties: Iterable[str]) -> str:
    quantity, name = TAKEOFF_LABEL_KINDS
    return name if any(key.startswith("name_") for key in properties) else quantity


def usable_page_scale(page) -> PageScale | None:
    factors = page and (page.scale_factor1, page.scale_factor2)
    if not factors or overlay_units_per_sheet_inch(*factors) is None:
        return None
    return float(factors[0]), float(factors[1])


def plan_items(project_data, plan_view, keys: Iterable[tuple]) -> dict[tuple, PlanItem]:
    loaded = {}
    if any(key[0].startswith("takeoff_") for key in keys):
        loaded.update(
            (("takeoff", item.uid), item) for item in project_data.get_all_takeoffs()
        )
    loaded.update(
        (("annotation", item.uid, item.annotation_type), item)
        for item in project_data.get_all_annotations()
    )
    found = {}
    for key in keys:
        if key[0].startswith("takeoff_"):
            item = loaded.get(("takeoff", key[1]))
            shown = [plan_view.get_takeoff(key[1])]
        else:
            item = loaded.get(("annotation", *key[1:]))
            view_keys = plan_view.find_annotation_keys_by_uid_type({key[1:]})
            shown = [plan_view.get_annotation(view_key) for view_key in view_keys]
        page = None if item is None else project_data.get_page(str(item.page_uid))
        scale = usable_page_scale(page)
        drawn = None
        if scale is not None and plan_view.drawn_scale_fits(page):
            drawn = plan_view.drawn_scale(item.page_uid)
        found[key] = PlanItem(
            item,
            item is not None and any(other is item for other in shown),
            scale,
            drawn or scale,
        )
    return found


def _rescaled(key: tuple, value, source: PageScale | None, target: PageScale | None):
    known = source is not None and target is not None and source != target
    if not known or not value or not key[0].endswith("_position"):
        return value
    if key[0] == "annotation_position":
        return rescale_annotation_position_between_page_scales(
            key[2], value, source, target
        )
    return rescale_position_between_page_scales(value, source, target)


def _record_key(kind: str, identity: Iterable[str], value) -> tuple:
    if (
        kind == "annotation_style"
        and [*identity][1] in _LETTERED_TYPES
        and [*value] == ["Color"]
    ):
        return ("annotation_text", *identity)
    return (kind, *identity)


def _recorded(key: tuple, kind: str, value):
    if key[0] != "annotation_text" or not value:
        return value
    if kind == "annotation_style":
        return {"FontColor": hex_color_to_int(value["Color"]), **value}
    if "FontColor" in value and key[2] in _LETTERED_TYPES:
        return {**value, "Color": int_color_to_hex(int(value["FontColor"] or 0))}
    return value


def _as_saved(key: tuple, kind: str, value):
    if key[0] != "annotation_text" or key[2] not in _LETTERED_TYPES or not value:
        return value
    in_style = kind == "annotation_style"
    return {
        name: field for name, field in value.items() if (name == "Color") == in_style
    }


def _loaded_value(kind: str, item, like):
    values = {name.lower(): field for name, field in vars(item).items()}
    if not isinstance(like, dict):
        return deepcopy(values.get(kind.rpartition("_")[2], like))
    if kind == "annotation_text":
        colours = {"Color": item.color, "FontColor": hex_color_to_int(item.color)}
        shown = {**colours, **item.properties}
        return {name: shown.get(name, field) for name, field in like.items()}
    return {name: values.get(name.lower(), field) for name, field in like.items()}


def _put_back(kind: str, item, value) -> None:
    if kind == "annotation_text":
        fields = dict(value)
        if "FontColor" in fields:
            number = int(fields["FontColor"] or 0)
            item.color = fields.pop("Color", int_color_to_hex(number))
        item.properties.update(fields)
        return
    fields = value if isinstance(value, dict) else {kind.rpartition("_")[2]: value}
    vars(item).update((name.lower(), deepcopy(field)) for name, field in fields.items())


def _joined(older, newer):
    if isinstance(older, dict) and isinstance(newer, dict):
        return {**older, **newer}
    return older if newer is None else newer


def _item_keys(item) -> list[tuple]:
    if isinstance(item, Takeoff):
        return [
            ("takeoff_position", item.uid),
            ("takeoff_rotation", item.uid),
            *(("takeoff_text", item.uid, kind) for kind in TAKEOFF_LABEL_KINDS),
        ]
    return [
        (kind, item.uid, item.annotation_type)
        for kind in ("annotation_position", "annotation_text", "annotation_style")
    ]


def _released(_stored: _StoredValue) -> None:
    return


def replay_completion(
    done: Callable[[QueuedMutationResult], None], finish: Callable[[bool], None]
) -> Callable[[QueuedMutationResult], None]:
    def complete(result: QueuedMutationResult) -> None:
        if result.outcome_status not in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }:
            finish(result.outcome_status == MutationOutcomeStatus.COMMITTED)
        done(result)

    return complete


class PlanEditSaves:
    def __init__(self) -> None:
        self._by_context: dict[Hashable, Counter[Hashable]] = {}
        self._finished: dict[Hashable, dict[Hashable, list[tuple]]] = {}
        self._unloaded_values = _StoredValues()

    def track(
        self, context: Hashable, items: Iterable[Hashable], pending: bool
    ) -> set[Hashable]:
        saves = self._by_context.setdefault(context, Counter())
        released: set[Hashable] = set()
        for item in items:
            if pending:
                saves[item] += 1
            elif saves[item] > 1:
                saves[item] -= 1
            else:
                del saves[item]
                released.add(item)
        if not saves:
            self._by_context.pop(context, None)
        return released

    def pending(self, context: Hashable) -> set[Hashable]:
        return set(self._by_context.get(context, ()))

    def begin(self, context: Hashable, items: Iterable[Hashable]) -> int:
        self.track(context, items, True)
        return next(_SAVE_NUMBERS)

    def _remember(
        self,
        context: Hashable,
        moves: dict[tuple, tuple[object, object]],
        find: PlanItems,
    ) -> dict[tuple, _StoredValue]:
        begun: dict[tuple, _StoredValue] = {}
        for key, item in find(moves).items():
            old, new = (
                _rescaled(key, value, item.drawn, item.scale) for value in moves[key]
            )
            values = self._unloaded_values if item.loaded is None else _LOADED_VALUES
            stored = values.get((context, key))
            same = stored is not None and stored.item() is item.loaded
            kept = same and (stored.waiting or stored.refused)
            if item.loaded is not None and not item.edited_in_place:
                old = _loaded_value(key[0], item.loaded, old)
            if stored is None:
                stored = _StoredValue(lambda: None, None, None)
                values[context, key] = stored
            if not kept:
                known = stored.waiting and isinstance(old, dict) and stored.value
                if known and item.loaded is not None:
                    known = _loaded_value(key[0], item.loaded, known)
                stored.value = deepcopy({**known, **old} if known else old)
                stored.scale = item.scale
            if not same and item.loaded is not None:
                stored.item = weakref.ref(item.loaded)
                weakref.finalize(item.loaded, _released, stored)
            stored.value = _joined(old, stored.value)
            begun[key] = stored
            moves[key] = old, (new, item.scale)
        return begun

    def begin_changes(
        self,
        context: Hashable,
        changes_by_kind: Mapping[str, Iterable[tuple]],
        find: PlanItems,
    ) -> PlanEditSave:
        moves: dict[tuple, tuple[object, object]] = {}
        kinds: dict[tuple, str] = {}
        for kind, items in changes_by_kind.items():
            for *identity, old, new in items:
                key = _record_key(kind, identity, new)
                kinds[key] = kind
                before = moves[key][0] if key in moves else _recorded(key, kind, old)
                moves[key] = before, _recorded(key, kind, new)
        begun = self._remember(context, moves, find)
        save = self.begin(context, moves)
        finished = False

        def answer(committed: bool) -> dict[str, list[tuple]]:
            before: dict[str, list[tuple]] = {}
            for key, (old, (new, scale)) in moves.items():
                stored = begun[key]
                value = old
                if save > stored.save:
                    value = _rescaled(key, stored.value, stored.scale, scale)
                if isinstance(old, dict):
                    value = {
                        name: value.get(name, field) for name, field in old.items()
                    }
                if value not in (None, [], {}):
                    before.setdefault(kinds[key], []).append(
                        (*key[1:], _as_saved(key, kinds[key], deepcopy(value)))
                    )
                if committed and save > stored.save:
                    known = _rescaled(key, stored.value, stored.scale, scale)
                    stored.value, stored.scale = _joined(known, new), scale
                    stored.save = save
            return before

        def finish(committed: bool, find: PlanItems) -> dict[str, list[tuple]]:
            nonlocal finished
            if finished:
                return {}
            finished = True
            due = self.finish(context, save, committed, moves)
            loaded = set()
            restores: dict[str, list[tuple]] = {}
            for key, item in find(due).items():
                stored = begun[key]
                shown, scale = due[key][1]
                value = _rescaled(key, stored.value, stored.scale, item.scale)
                if item.loaded is not None:
                    loaded.add(key)
                    if item.loaded is not stored.item():
                        value = _loaded_value(key[0], item.loaded, value)
                    elif not item.edited_in_place:
                        _put_back(key[0], item.loaded, value)
                values = (
                    _rescaled(key, value, item.scale, item.drawn),
                    _rescaled(key, shown, scale, item.drawn),
                )
                kind = key[0]
                if kind != kinds[key] and set(value) == {"Color", "FontColor"}:
                    kind = kinds[key]
                values = [_as_saved(key, kind, field) for field in values]
                restores.setdefault(kind, []).append((*key[1:], *values))
            for key, stored in begun.items():
                stored.waiting.discard(answer)
                stored.refused = key in loaded
            return restores

        for stored in begun.values():
            stored.waiting.add(answer)
        return PlanEditSave(answer, finish)

    def deleted_items_settlement(
        self, context: Hashable, items: Iterable, find: PlanItems
    ) -> Callable[[], None]:
        saved = {}
        moves = {}
        for item in items:
            for key in _item_keys(item):
                stored = _LOADED_VALUES.get((context, key))
                if stored is not None and (stored.waiting or stored.refused):
                    saved[key] = item
                    moves[key] = (_loaded_value(key[0], item, stored.value),) * 2

        def find_as_saved(keys: Iterable[tuple]) -> dict[tuple, PlanItem]:
            return {
                key: item._replace(drawn=item.scale) for key, item in find(keys).items()
            }

        begun = self._remember(context, moves, find_as_saved) if moves else {}

        def settle() -> None:
            for key, stored in begun.items():
                scale = moves[key][1][1]
                value = _rescaled(key, stored.value, stored.scale, scale)
                _put_back(key[0], saved[key], value)

        return settle

    def begin_replay(
        self,
        context: Hashable,
        values_by_kind: Mapping[str, Iterable[tuple]],
        find: PlanItems,
    ) -> Callable[[bool], None]:
        replayed = {}
        for kind, items in values_by_kind.items():
            for *identity, value in items:
                key = _record_key(kind, identity, value)
                replayed[key] = _recorded(key, kind, value)
        items = find(replayed)
        shown = {
            key: (_loaded_value(key[0], items[key].loaded, value),) * 2
            for key, value in replayed.items()
            if items[key].loaded is not None
        }
        scales = {key: item.scale for key, item in items.items()}
        begun = self._remember(
            context, shown, lambda keys: {key: items[key] for key in keys}
        )
        save = next(_SAVE_NUMBERS)

        def committed() -> None:
            for key, value in replayed.items():
                stored = _LOADED_VALUES.get((context, key))
                if stored is not None and save > stored.save:
                    known = _rescaled(key, stored.value, stored.scale, scales[key])
                    stored.value = _joined(known, deepcopy(value))
                    stored.scale, stored.save = scales[key], save

        def finish(saved: bool) -> None:
            for stored in begun.values():
                stored.waiting.discard(committed)
            if saved:
                committed()

        for stored in begun.values():
            stored.waiting.add(committed)
        return finish

    def finish(
        self,
        context: Hashable,
        save: int,
        committed: bool,
        moves: dict[Hashable, tuple[object, object]],
    ) -> dict[Hashable, object]:
        released = self.track(context, moves, False)
        finished = self._finished.setdefault(context, {})
        for item, (old, new) in moves.items():
            finished.setdefault(item, []).append((save, committed, old, new))
        due = {}
        for item in released:
            outcomes = sorted(finished.pop(item, []), key=lambda outcome: outcome[0])
            saved = [new for _number, ok, _old, new in outcomes if ok]
            newest = max((number for number, ok, _, _ in outcomes if ok), default=-1)
            failed = [
                old for number, ok, old, _ in outcomes if not ok and number > newest
            ]
            target = saved[-1] if saved else failed[0] if failed else None
            if failed and target is not None:
                due[item] = (target, outcomes[-1][3])
        if not finished:
            self._finished.pop(context, None)
        return due
