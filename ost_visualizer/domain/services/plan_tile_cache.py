from collections import OrderedDict
from collections.abc import Collection, Hashable, Iterable


class PlanTileCache:
    def __init__(self, budget_bytes: int):
        self.budget_bytes = max(0, int(budget_bytes))
        self.used_bytes = 0
        self._entries: OrderedDict[Hashable, int] = OrderedDict()

    def __contains__(self, key: Hashable) -> bool:
        return key in self._entries

    def __len__(self) -> int:
        return len(self._entries)

    def keys(self) -> list[Hashable]:
        return list(self._entries)

    def touch(self, keys: Iterable[Hashable]) -> None:
        for key in keys:
            if key in self._entries:
                self._entries.move_to_end(key)

    def put(
        self,
        key: Hashable,
        size_bytes: int,
        protected: Collection[Hashable] = (),
    ) -> list[Hashable]:
        self.remove(key)
        self._entries[key] = max(0, int(size_bytes))
        self.used_bytes += self._entries[key]
        return self._evict_over_budget({*protected, key}, key)

    def set_budget(
        self, budget_bytes: int, protected: Collection[Hashable] = ()
    ) -> list[Hashable]:
        self.budget_bytes = max(0, int(budget_bytes))
        return self._evict_over_budget(set(protected), None)

    def remove(self, key: Hashable) -> bool:
        size = self._entries.pop(key, None)
        if size is None:
            return False
        self.used_bytes -= size
        return True

    def clear(self) -> list[Hashable]:
        keys = list(self._entries)
        self._entries.clear()
        self.used_bytes = 0
        return keys

    def _evict_over_budget(
        self, protected: Collection[Hashable], newest: Hashable | None
    ) -> list[Hashable]:
        evicted = []
        kept_bytes = sum(
            size for key, size in self._entries.items() if key in protected
        )
        if newest in self._entries and kept_bytes > self.budget_bytes:
            self.remove(newest)
            return [newest]
        for key in list(self._entries):
            if self.used_bytes <= self.budget_bytes:
                break
            if key in protected:
                continue
            self.remove(key)
            evicted.append(key)
        if self.used_bytes > self.budget_bytes and newest in self._entries:
            self.remove(newest)
            evicted.append(newest)
        return evicted
