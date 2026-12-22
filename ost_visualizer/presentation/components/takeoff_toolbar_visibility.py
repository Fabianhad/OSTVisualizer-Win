from PySide6 import QtCore, QtWidgets

from ..errors import takeoff_toolbar_bindings_must_match
from ..utils.dock_items import TAKEOFF_STRIP_TOOLBARS
from ..utils.plan_tool_registry import TAKEOFF_TOOLBAR_ITEMS
from .dock_host import DockHost
from .toolbar_overflow import ToolbarOverflowWidgetAction, set_widget_action_visible


class TakeoffToolbarVisibilityController(QtCore.QObject):
    def __init__(
        self,
        dock_host: DockHost,
        items: dict[str, QtWidgets.QWidgetAction],
    ) -> None:
        super().__init__(dock_host)
        if tuple(items) != tuple(spec.key for spec in TAKEOFF_TOOLBAR_ITEMS):
            raise takeoff_toolbar_bindings_must_match()
        self._dock_host = dock_host
        self._items = dict(items)
        self._applying = False
        for key, action in self._items.items():
            action.setObjectName(key)
            action.visibleChanged.connect(self._sync_groups)

    def apply_hidden_items(self, hidden: tuple[str, ...]) -> None:
        hidden_keys = set(hidden)
        self._applying = True
        try:
            for key, action in self._items.items():
                if isinstance(action, ToolbarOverflowWidgetAction):
                    action.set_toolbar_visible(key not in hidden_keys)
                else:
                    set_widget_action_visible(action, key not in hidden_keys)
        finally:
            self._applying = False
        self._sync_groups()

    def _sync_groups(self) -> None:
        if self._applying:
            return
        for toolbar in TAKEOFF_STRIP_TOOLBARS:
            self._dock_host.set_item_available(
                toolbar.key,
                any(
                    self._items[item.key].isVisible()
                    for item in TAKEOFF_TOOLBAR_ITEMS
                    if item.group == toolbar.label
                ),
            )
