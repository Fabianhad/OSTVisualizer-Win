from PySide6 import QtCore, QtWidgets
from shiboken6 import getCppPointer, wrapInstance

from ..config import NO_MARGINS, NO_SPACING
from ..errors import (
    dock_module_is_stale,
    dock_module_unavailable,
    saved_dock_layout_unreadable,
)
from ..texts import (
    DOCK_HOST_TOOLTIP_ATTACH,
    DOCK_HOST_TOOLTIP_CLOSE,
    DOCK_HOST_TOOLTIP_DETACH,
    DOCK_HOST_TOOLTIP_HIDE_AT_EDGE,
    DOCK_HOST_TOOLTIP_KEEP_OPEN,
)

try:
    from . import ost_dock
except ImportError as import_error:
    raise dock_module_unavailable(import_error) from import_error

DOCK_API_VERSION = 2
DOCK_AREA_TOP = "top"
DOCK_AREA_LEFT = "left"
DOCK_AREA_RIGHT = "right"
DOCK_AREA_BOTTOM = "bottom"


def require_dock_api(version: int) -> None:
    if version != DOCK_API_VERSION:
        raise dock_module_is_stale(version, DOCK_API_VERSION)


require_dock_api(ost_dock.API_VERSION)


def _address(widget: QtWidgets.QWidget) -> int:
    return getCppPointer(widget)[0]


class DockHost(QtWidgets.QWidget):
    layout_changed = QtCore.Signal()
    item_visibility_changed = QtCore.Signal(str, bool)
    item_menu_requested = QtCore.Signal(QtCore.QPoint)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._hosted: dict[str, QtWidgets.QWidget] = {}
        self._central: QtWidgets.QWidget | None = None
        self._native = ost_dock.DockHost(_address(self))
        self._surface = wrapInstance(self._native.address(), QtWidgets.QWidget)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setSpacing(NO_SPACING)
        layout.addWidget(self._surface)
        self._native.set_texts(
            close=DOCK_HOST_TOOLTIP_CLOSE,
            detach=DOCK_HOST_TOOLTIP_DETACH,
            attach=DOCK_HOST_TOOLTIP_ATTACH,
            hide=DOCK_HOST_TOOLTIP_HIDE_AT_EDGE,
            pin=DOCK_HOST_TOOLTIP_KEEP_OPEN,
        )
        for signal, slot in (
            ("layoutChanged()", "_on_layout_changed()"),
            (
                "itemVisibilityChanged(QString,bool)",
                "_on_item_visibility_changed(QString,bool)",
            ),
            ("itemMenuRequested(QPoint)", "_on_item_menu_requested(QPoint)"),
        ):
            QtCore.QObject.connect(
                self._surface, QtCore.SIGNAL(signal), self, QtCore.SLOT(slot)
            )

    @QtCore.Slot()
    def _on_layout_changed(self) -> None:
        self.layout_changed.emit()

    @QtCore.Slot(str, bool)
    def _on_item_visibility_changed(self, item_id: str, visible: bool) -> None:
        self.item_visibility_changed.emit(item_id, visible)

    @QtCore.Slot(QtCore.QPoint)
    def _on_item_menu_requested(self, position: QtCore.QPoint) -> None:
        self.item_menu_requested.emit(position)

    def set_central_widget(self, widget: QtWidgets.QWidget) -> None:
        self._native.set_central(_address(widget))
        self._central = widget

    def add_toolbar(
        self,
        item_id: str,
        title: str,
        toolbar: QtWidgets.QToolBar,
        area: str = DOCK_AREA_TOP,
        *,
        new_line: bool = False,
    ) -> None:
        self._native.host_toolbar(item_id, title, _address(toolbar), area, new_line)
        self._hosted[item_id] = toolbar

    def add_panel(
        self,
        item_id: str,
        title: str,
        content: QtWidgets.QWidget,
        area: str = DOCK_AREA_LEFT,
        *,
        tab_with: str = "",
        least_width: int = 0,
        stretch: int = 0,
    ) -> None:
        self._native.host_panel(
            item_id, title, _address(content), area, tab_with, least_width, stretch
        )
        self._hosted[item_id] = content

    def set_area_extent(self, area: str, extent: int) -> None:
        self._native.set_area_extent(area, extent)

    def set_panel_length(self, item_id: str, length: int) -> None:
        self._native.set_panel_length(item_id, length)

    def owns_window(self, window: QtWidgets.QWidget | None) -> bool:
        return window is not None and window.parentWidget() is self._surface

    def item_ids(self) -> tuple[str, ...]:
        return tuple(self._hosted)

    def remember_default_layout(self) -> None:
        self._native.remember_default()

    def reset_layout(self) -> None:
        self._native.reset()

    def save_layout(self) -> str:
        return self._native.save()

    def restore_layout(self, text: str) -> None:
        try:
            self._native.restore(text)
        except TypeError as error:
            raise saved_dock_layout_unreadable() from error

    def layout_problems(self) -> list[str]:
        return self._native.problems()

    def item_mode(self, item_id: str) -> str:
        return self._native.mode(item_id)

    def item_area(self, item_id: str) -> str:
        return self._native.area(item_id)

    def is_item_visible(self, item_id: str) -> bool:
        return self._native.item_visible(item_id)

    def is_item_shown(self, item_id: str) -> bool:
        return self._native.item_shown(item_id)

    def set_item_visible(self, item_id: str, visible: bool) -> None:
        self._native.set_item_visible(item_id, visible)

    def set_item_available(self, item_id: str, available: bool) -> None:
        self._native.set_item_available(item_id, available)

    def float_items(self, item_ids: list[str], rect: QtCore.QRect) -> None:
        self._native.float_items(item_ids, rect.getRect())

    def redock_items(self, item_ids: list[str]) -> None:
        self._native.redock(item_ids)

    def set_auto_hidden(self, item_id: str, hidden: bool) -> None:
        self._native.set_auto_hidden(item_id, hidden)

    def set_current_panel(self, item_id: str) -> None:
        self._native.set_current(item_id)

    def open_edge_panel(self, item_id: str) -> None:
        self._native.open_slide(item_id)

    def open_edge_panel_id(self) -> str:
        return self._native.slide_item()

    def is_interacting(self) -> bool:
        return self._native.interacting()

    def item_rect(self, item_id: str) -> QtCore.QRect:
        return QtCore.QRect(*self._native.item_rect(item_id))
