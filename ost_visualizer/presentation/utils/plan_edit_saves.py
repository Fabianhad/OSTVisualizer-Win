import itertools
import weakref
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import NamedTuple

from ...domain.entities.annotation import hex_color_to_int, int_color_to_hex
from ...domain.entities.overlay import overlay_units_per_sheet_inch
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


_SAVE_NUMBERS = itertools.count()
_StoredValues = weakref.WeakValueDictionary[Hashable, _StoredValue]
_LOADED_VALUES = _StoredValues()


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
        scale = drawn = None
        factors = page and (page.scale_factor1, page.scale_factor2)
        if factors and overlay_units_per_sheet_inch(*factors) is not None:
            scale = float(factors[0]), float(factors[1])
            if plan_view.drawn_scale_fits(page):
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


def _loaded_value(kind: str, item, like):
    values = {name.lower(): field for name, field in vars(item).items()}
    if not isinstance(like, dict):
        return deepcopy(values.get(kind.rpartition("_")[2], like))
    if kind == "annotation_text":
        shown = {"FontColor": hex_color_to_int(item.color), **item.properties}
        return {name: shown.get(name, field) for name, field in like.items()}
    return {name: values.get(name.lower(), field) for name, field in like.items()}


def _put_back(kind: str, item, value) -> None:
    if kind == "annotation_text":
        item.properties.update(value)
        if "FontColor" in value:
            item.color = int_color_to_hex(int(value["FontColor"] or 0))
        return
    fields = value if isinstance(value, dict) else {kind.rpartition("_")[2]: value}
    vars(item).update((name.lower(), deepcopy(field)) for name, field in fields.items())
    if (
        kind == "annotation_style"
        and "Color" in fields
        and (item.is_text or item.is_dimension)
    ):
        item.properties["FontColor"] = hex_color_to_int(item.color)


def _joined(older, newer):
    if isinstance(older, dict) and isinstance(newer, dict):
        return {**older, **newer}
    return older if newer is None else newer


def _released(_stored: _StoredValue) -> None:
    return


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

    def begin_changes(
        self,
        context: Hashable,
        changes_by_kind: Mapping[str, Iterable[tuple]],
        find: PlanItems,
    ) -> PlanEditSave:
        moves: dict[tuple, tuple[object, object]] = {}
        for kind, items in changes_by_kind.items():
            for *identity, old, new in items:
                key = (kind, *identity)
                moves[key] = (moves[key][0] if key in moves else old, new)
        begun: dict[tuple, _StoredValue] = {}
        for key, item in find(moves).items():
            old, new = (
                _rescaled(key, value, item.drawn, item.scale) for value in moves[key]
            )
            values = self._unloaded_values if item.loaded is None else _LOADED_VALUES
            stored = values.get((context, key))
            same = stored is not None and stored.item() is item.loaded
            kept = same and (stored.waiting or stored.refused)
            if not kept and item.loaded is not None and not item.edited_in_place:
                value = _loaded_value(key[0], item.loaded, old)
                old = old if value == new else value
            if stored is None:
                stored = _StoredValue(lambda: None, None, None)
                values[context, key] = stored
            if not kept:
                stored.value, stored.scale = deepcopy(old), item.scale
            if not same and item.loaded is not None:
                stored.item = weakref.ref(item.loaded)
                weakref.finalize(item.loaded, _released, stored)
            stored.value = _joined(old, stored.value)
            begun[key] = stored
            moves[key] = old, (new, item.scale)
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
                    before.setdefault(key[0], []).append((*key[1:], deepcopy(value)))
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
                restores.setdefault(key[0], []).append(
                    (
                        *key[1:],
                        _rescaled(key, value, item.scale, item.drawn),
                        _rescaled(key, shown, scale, item.drawn),
                    )
                )
            for key, stored in begun.items():
                stored.waiting.discard(answer)
                stored.refused = key in loaded
            return restores

        for stored in begun.values():
            stored.waiting.add(answer)
        return PlanEditSave(answer, finish)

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
