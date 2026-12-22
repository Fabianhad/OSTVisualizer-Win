import math

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsTextItem,
)

_SMOOTHING_SCALE_TOLERANCE = 0.01
NAMED_VIEW_LABEL_ITEM_KIND = "namedview_label"
NAMED_VIEW_LABEL_BACKGROUND_ITEM_KIND = "namedview_label_bg"
DIMENSION_LABEL_ITEM_KIND = "dimension_label"


class PlanGraphicsScene(QGraphicsScene):
    def focusNextPrevChild(self, forward: bool) -> bool:
        return super().focusNextPrevChild(forward) and self.focusItem() is not None


class _ImageGraphicsItem(QGraphicsItem):
    def __init__(
        self,
        image: QImage,
        rect: QRectF,
        source_rect: QRectF,
        smooth_when_not_upscaled: bool = True,
    ):
        super().__init__()
        self._image = image
        self._rect = rect
        self._source_rect = source_rect
        self._smooth_when_not_upscaled = smooth_when_not_upscaled
        self._covered_widget = None

    def set_covered_widget(self, widget) -> None:
        self._covered_widget = widget

    def paints_on(self, widget) -> bool:
        return widget is None or widget is not self._covered_widget

    def boundingRect(self) -> QRectF:
        return self._rect

    def clear_image(self) -> None:
        self._image = QImage()

    def _should_smooth_transform(self, painter: QPainter) -> bool:
        if self._smooth_when_not_upscaled:
            return True
        if self._image.width() <= 0 or self._image.height() <= 0:
            return False
        transform = painter.worldTransform()
        origin = transform.map(QPointF(0.0, 0.0))
        x_axis = transform.map(QPointF(1.0, 0.0))
        y_axis = transform.map(QPointF(0.0, 1.0))
        dpr = painter.device().devicePixelRatioF()
        x_scale = math.hypot(x_axis.x() - origin.x(), x_axis.y() - origin.y()) * dpr
        y_scale = math.hypot(y_axis.x() - origin.x(), y_axis.y() - origin.y()) * dpr
        x_device_pixels_per_image_pixel = (
            x_scale * self._rect.width() / self._image.width()
        )
        y_device_pixels_per_image_pixel = (
            y_scale * self._rect.height() / self._image.height()
        )
        min_crisp_ratio = 1.0 - _SMOOTHING_SCALE_TOLERANCE
        max_crisp_ratio = 1.0 + _SMOOTHING_SCALE_TOLERANCE
        return not (
            min_crisp_ratio <= x_device_pixels_per_image_pixel <= max_crisp_ratio
            and min_crisp_ratio <= y_device_pixels_per_image_pixel <= max_crisp_ratio
        )

    def paint(self, painter, _option, _widget=None):
        if not self.paints_on(_widget):
            return
        if not self._image.isNull():
            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform,
                self._should_smooth_transform(painter),
            )
            painter.drawImage(
                self._rect,
                self._image,
                self._source_rect,
            )


class ImageBackgroundItem(_ImageGraphicsItem):
    def __init__(self, image: QImage, scene_width: float, scene_height: float):
        super().__init__(
            image,
            QRectF(0.0, 0.0, scene_width, scene_height),
            QRectF(0.0, 0.0, float(image.width()), float(image.height())),
        )


class CoverablePixmapItem(QGraphicsPixmapItem):
    def __init__(self, pixmap):
        super().__init__(pixmap)
        self._covered_widget = None
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def set_covered_widget(self, widget) -> None:
        if widget is self._covered_widget:
            return
        self._covered_widget = widget
        self.setCacheMode(
            QGraphicsItem.CacheMode.DeviceCoordinateCache
            if widget is None
            else QGraphicsItem.CacheMode.NoCache
        )

    def paints_on(self, widget) -> bool:
        return widget is None or widget is not self._covered_widget

    def paint(self, painter, option, widget=None):
        if self.paints_on(widget):
            super().paint(painter, option, widget)


class TileGraphicsItem(_ImageGraphicsItem):
    def __init__(self, image: QImage, scene_rect: QRectF, source_rect: QRectF):
        super().__init__(
            image,
            scene_rect,
            source_rect=source_rect,
            smooth_when_not_upscaled=False,
        )


class ClippedTextGraphicsItem(QGraphicsTextItem):
    def __init__(self, text: str, clip_rect: QRectF):
        super().__init__(text)
        self._clip_rect = QRectF(clip_rect)

    def boundingRect(self) -> QRectF:
        return QRectF(self._clip_rect)

    def text_bounding_rect(self) -> QRectF:
        return QGraphicsTextItem.boundingRect(self)

    def clip_rect(self) -> QRectF:
        return QRectF(self._clip_rect)

    def set_clip_rect(self, rect: QRectF) -> None:
        self.prepareGeometryChange()
        self._clip_rect = QRectF(rect)
        self.update()

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setClipRect(self._clip_rect)
        super().paint(painter, option, widget)
        painter.restore()
