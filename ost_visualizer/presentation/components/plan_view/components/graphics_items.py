import math
from dataclasses import dataclass, replace

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QImage, QPainter, QTransform
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsTextItem,
)

from ....visualization.pdf.renderers.annotation_renderer import (
    text_angle_on_page,
    upright_label_angle,
)

_SMOOTHING_SCALE_TOLERANCE = 0.01
NAMED_VIEW_LABEL_ITEM_KIND = "namedview_label"
NAMED_VIEW_LABEL_BACKGROUND_ITEM_KIND = "namedview_label_bg"
DIMENSION_LABEL_ITEM_KIND = "dimension_label"
PAGE_TEXT_LAYOUT_DATA = 4
_DIRECTION_DECIMALS = 9


@dataclass(frozen=True)
class PageTextLayout:
    position: QPointF
    origin: QPointF
    angle: float
    line_direction: QPointF | None = None
    anchor: QRectF | None = None
    anchor_gap: float = 0.0
    page_transform: QTransform | None = None


def set_text_layout(
    item: QGraphicsTextItem, line_direction: QPointF | None = None
) -> None:
    item.setData(
        PAGE_TEXT_LAYOUT_DATA,
        PageTextLayout(
            item.pos(),
            item.transformOriginPoint(),
            item.rotation(),
            line_direction=line_direction,
        ),
    )


def set_upright_label_layout(
    item: QGraphicsTextItem, anchor: QRectF, anchor_gap: float
) -> None:
    _place_upright_label(item, anchor, anchor_gap)
    item.setData(
        PAGE_TEXT_LAYOUT_DATA,
        PageTextLayout(
            item.pos(),
            item.transformOriginPoint(),
            item.rotation(),
            anchor=anchor,
            anchor_gap=anchor_gap,
        ),
    )


def center_upright_label(item: QGraphicsTextItem, center: tuple[float, float]) -> None:
    set_upright_label_layout(
        item, QRectF(*center, 0.0, 0.0), -item.boundingRect().height() / 2.0
    )


def put_upright_label_below(
    item: QGraphicsTextItem, upper_item: QGraphicsTextItem, gap: float
) -> None:
    upper = upper_item.data(PAGE_TEXT_LAYOUT_DATA)
    set_upright_label_layout(
        item,
        upper.anchor,
        upper.anchor_gap + upper_item.boundingRect().height() + gap,
    )


def text_layout_position(item: QGraphicsTextItem) -> QPointF:
    layout = item.data(PAGE_TEXT_LAYOUT_DATA)
    return item.pos() if layout is None else layout.position


def apply_page_transform(item: QGraphicsItem, transform: QTransform) -> None:
    if isinstance(item, QGraphicsTextItem):
        place_text_on_page(item, transform)
    else:
        item.setTransform(transform)


def place_text_on_page(item: QGraphicsTextItem, transform: QTransform | None) -> None:
    if transform is None:
        transform = QTransform()
    if item.data(PAGE_TEXT_LAYOUT_DATA) is None:
        set_text_layout(item)
    layout = item.data(PAGE_TEXT_LAYOUT_DATA)
    if layout.page_transform == transform:
        return
    item.setData(
        PAGE_TEXT_LAYOUT_DATA, replace(layout, page_transform=QTransform(transform))
    )
    if layout.anchor is not None:
        _place_upright_label(item, transform.mapRect(layout.anchor), layout.anchor_gap)
    elif transform.isIdentity():
        item.setTransformOriginPoint(layout.origin)
        item.setRotation(layout.angle)
        item.setPos(layout.position)
    else:
        _place_turned_text(item, layout, transform)


def update_text_on_page(item: QGraphicsTextItem) -> None:
    layout = item.data(PAGE_TEXT_LAYOUT_DATA)
    if layout is None or layout.page_transform is None:
        return
    item.setData(PAGE_TEXT_LAYOUT_DATA, replace(layout, page_transform=None))
    place_text_on_page(item, layout.page_transform)


def is_mirrored(transform: QTransform) -> bool:
    return transform.determinant() < 0


@dataclass(frozen=True)
class TextTurnPreview:
    item: QGraphicsTextItem
    position: QPointF
    origin: QPointF
    angle: float
    center: QPointF
    layout: PageTextLayout | None

    @classmethod
    def of(cls, item: QGraphicsTextItem) -> "TextTurnPreview":
        return cls(
            item,
            item.pos(),
            item.transformOriginPoint(),
            item.rotation(),
            item.mapToScene(item.boundingRect().center()),
            item.data(PAGE_TEXT_LAYOUT_DATA),
        )

    def turn(self, pivot: QPointF, degrees: float) -> None:
        if not degrees:
            self.item.setTransformOriginPoint(self.origin)
            self.item.setRotation(self.angle)
            self.item.setPos(self.position)
            return
        turned = QTransform().rotate(degrees)
        angle = self.angle + degrees
        center = pivot + turned.map(self.center - pivot)
        layout = self.layout
        if layout is not None and layout.line_direction is not None:
            page = layout.page_transform or QTransform()
            line_direction = _mapped_direction(page, layout.line_direction)
            angle = _upright_angle(turned.map(line_direction))
            model_turn = -degrees if is_mirrored(page) else degrees
            label_turn = (
                _upright_angle(
                    QTransform().rotate(model_turn).map(layout.line_direction)
                )
                - layout.angle
                - model_turn
            )
            if math.cos(math.radians(label_turn)) < 0.0:
                center -= 2.0 * turned.map(
                    _mapped_direction(page, _center_offset(self.item, layout))
                )
        _center_text(self.item, center, angle)


def _place_upright_label(
    item: QGraphicsTextItem, anchor: QRectF, anchor_gap: float
) -> None:
    item.setPos(
        anchor.center().x() - item.boundingRect().width() / 2.0,
        anchor.bottom() + anchor_gap,
    )


def _place_turned_text(
    item: QGraphicsTextItem, layout: PageTextLayout, transform: QTransform
) -> None:
    center = layout.position + layout.origin + _center_offset(item, layout)
    if layout.line_direction is not None:
        angle = _upright_angle(_mapped_direction(transform, layout.line_direction))
    else:
        mirrored = is_mirrored(transform)
        side = -1.0 if mirrored else 1.0
        angle = text_angle_on_page(
            layout.angle,
            -math.degrees(math.atan2(side * transform.m12(), side * transform.m11())),
            flip_x=mirrored,
            flip_y=False,
        )
    _center_text(item, transform.map(center), angle)


def _center_offset(item: QGraphicsTextItem, layout: PageTextLayout) -> QPointF:
    return (
        QTransform()
        .rotate(layout.angle)
        .map(item.boundingRect().center() - layout.origin)
    )


def _center_text(item: QGraphicsTextItem, center: QPointF, angle: float) -> None:
    local_center = item.boundingRect().center()
    item.setTransformOriginPoint(local_center)
    item.setRotation(angle)
    item.setPos(center - local_center)


def _mapped_direction(transform: QTransform, direction: QPointF) -> QPointF:
    return transform.map(direction) - transform.map(QPointF(0.0, 0.0))


def _upright_angle(direction: QPointF) -> float:
    length = math.hypot(direction.x(), direction.y())
    return upright_label_angle(
        round(direction.x() / length, _DIRECTION_DECIMALS),
        round(direction.y() / length, _DIRECTION_DECIMALS),
    )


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
