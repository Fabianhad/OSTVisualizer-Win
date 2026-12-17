import itertools
from collections import Counter
from collections.abc import Hashable, Iterable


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
