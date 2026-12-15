from collections.abc import Callable
from typing import Any

from .errors import service_not_found


class ServiceContainer:
    def __init__(self):
        self._services: dict[str, Any] = {}
        self._factories: dict[str, Callable] = {}
        self._singletons: dict[str, Any] = {}

    def register_instance(self, name: str, instance: Any):
        self._services[name] = instance

    def register_singleton(self, name: str, factory: Callable):
        self._factories[name] = factory
        self._singletons[name] = None

    def get(self, name: str) -> Any:
        if name in self._services:
            return self._services[name]
        if name in self._singletons:
            if self._singletons[name] is None:
                self._singletons[name] = self._factories[name]()
            return self._singletons[name]
        raise service_not_found(name)

    def get_by_interface(self, iface: type) -> list[Any]:
        results = [svc for svc in self._services.values() if isinstance(svc, iface)]
        results.extend(
            singleton
            for singleton in self._singletons.values()
            if singleton is not None and isinstance(singleton, iface)
        )
        return results

    def clear(self) -> None:
        self._services.clear()
        self._factories.clear()
        self._singletons.clear()
