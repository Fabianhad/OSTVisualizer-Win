from PySide6 import QtCore, QtGui, QtWidgets

_NO_MAXIMUM = 16777215
_CONTENT_EVENTS = frozenset(
    {
        QtCore.QEvent.Type.LayoutRequest,
        QtCore.QEvent.Type.StyleChange,
        QtCore.QEvent.Type.FontChange,
    }
)


class ContentToolBar(QtWidgets.QToolBar):
    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.orientationChanged.connect(self._fit_to_content)
        self.topLevelChanged.connect(self._fit_to_content)

    def event(self, event: QtCore.QEvent) -> bool:
        handled = super().event(event)
        if event.type() in _CONTENT_EVENTS:
            self._fit_to_content()
        return handled

    def _fit_to_content(self, *_args) -> None:
        if self.isFloating():
            self.setMaximumSize(_NO_MAXIMUM, _NO_MAXIMUM)
            return
        size = self.sizeHint()
        horizontal = self.orientation() == QtCore.Qt.Orientation.Horizontal
        if horizontal:
            self.setMaximumSize(size.width(), _NO_MAXIMUM)
        else:
            self.setMaximumSize(_NO_MAXIMUM, size.height())
        window = self.parentWidget()
        if not isinstance(window, QtWidgets.QMainWindow) or not self.isVisible():
            return
        central = window.centralWidget()
        if horizontal:
            self.resize(min(size.width(), window.width() - self.x()), self.height())
        elif central is not None:
            room = central.geometry().bottom() + 1 - self.y()
            self.resize(self.width(), min(size.height(), room))

    def _grip_rect(self) -> QtCore.QRect:
        extent = self.style().pixelMetric(
            QtWidgets.QStyle.PixelMetric.PM_ToolBarHandleExtent, None, self
        )
        if self.orientation() == QtCore.Qt.Orientation.Vertical:
            return QtCore.QRect(0, 0, self.width(), extent)
        if self.layoutDirection() == QtCore.Qt.LayoutDirection.RightToLeft:
            return QtCore.QRect(self.width() - extent, 0, extent, self.height())
        return QtCore.QRect(0, 0, extent, self.height())

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        if self.isFloating():
            super().paintEvent(event)
            return
        painter = QtWidgets.QStylePainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        if not self.isMovable():
            return
        option = QtWidgets.QStyleOption()
        option.initFrom(self)
        option.rect = self._grip_rect()
        if self.orientation() == QtCore.Qt.Orientation.Horizontal:
            option.state |= QtWidgets.QStyle.StateFlag.State_Horizontal
        painter.drawPrimitive(
            QtWidgets.QStyle.PrimitiveElement.PE_IndicatorToolBarHandle, option
        )
