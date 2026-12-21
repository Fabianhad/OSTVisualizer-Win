import itertools
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import NamedTuple


class PlanChangeRestore(NamedTuple):
    apply: Callable[[list], None]
    changes: list


class PlanEditSaves:
    def __init__(self) -> None:
        self._by_context: dict[Hashable, Counter[Hashable]] = {}
        self._numbers = itertools.count()
        self._finished: dict[Hashable, dict[Hashable, list[tuple]]] = {}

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

    def newer(self, context: Hashable) -> set[Hashable]:
        saves = self._by_context.get(context, Counter())
        return {item for item, count in saves.items() if count > 1}

    def begin(self, context: Hashable, items: Iterable[Hashable]) -> int:
        self.track(context, items, True)
        return next(self._numbers)

    def begin_changes(
        self, context: Hashable, changes_by_kind: Mapping[str, Iterable[tuple]]
    ) -> Callable[[bool], dict[str, list[tuple]]]:
        changes = {
            kind: [tuple(change) for change in items]
            for kind, items in changes_by_kind.items()
        }
        moves: dict[Hashable, tuple[object, object]] = {}
        for kind, items in changes.items():
            for change in items:
                key = (kind, *change[:-2])
                first_old = moves[key][0] if key in moves else change[-2]
                moves[key] = (first_old, change[-1])
        save = self.begin(context, moves)
        finished = False

        def finish(committed: bool) -> dict[str, list[tuple]]:
            nonlocal finished
            if finished:
                return {}
            finished = True
            due = self.finish(context, save, committed, moves)
            restores: dict[str, list[tuple]] = {}
            for kind, items in changes.items():
                for change in items:
                    key = (kind, *change[:-2])
                    if key in due:
                        restores.setdefault(kind, []).append(
                            (*change[:-2], *due.pop(key))
                        )
            return restores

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
