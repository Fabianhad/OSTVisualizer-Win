import gc
from collections.abc import Callable

from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt

from ...domain.entities.config import Config
from ..config import (
    DIALOG_HEADER_FONT_SIZE,
    SPLASH_MESSAGE_FONT_SIZE,
    SPLASH_TITLE_FONT_SIZE,
)
from .palette_themes import build_palette, palette_theme

_DARK_BACKGROUND_LIGHTNESS = 0.5


_INDICATORS = (
    QtWidgets.QStyle.PrimitiveElement.PE_IndicatorCheckBox,
    QtWidgets.QStyle.PrimitiveElement.PE_IndicatorRadioButton,
    QtWidgets.QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
)
_INACTIVE = QtGui.QPalette.ColorGroup.Inactive
_COLOR_SCHEMES = {
    Config.THEME_DARK: Qt.ColorScheme.Dark,
    Config.THEME_LIGHT: Qt.ColorScheme.Light,
}


class _ThemeState:
    choice = Config.THEME_SYSTEM
    palette_set = False


class ActiveIndicatorStyle(QtWidgets.QProxyStyle):
    def __init__(self, base: QtWidgets.QStyle):
        name = base.objectName()
        super().__init__(base)
        self.setObjectName(name)

    def drawPrimitive(self, element, option, painter, widget=None):
        if (
            element in _INDICATORS
            and option is not None
            and option.palette.currentColorGroup() == _INACTIVE
        ):
            option = type(option)(option)
            palette = QtGui.QPalette(option.palette)
            palette.setCurrentColorGroup(QtGui.QPalette.ColorGroup.Active)
            option.palette = palette
        super().drawPrimitive(element, option, painter, widget)


def configure_application_style(app: QtWidgets.QApplication) -> None:
    if (
        app.platformName() == "windows"
        and app.style().objectName().lower() == "windowsvista"
    ):
        app.setStyle("Fusion")
    if not isinstance(app.style(), ActiveIndicatorStyle):
        base = QtWidgets.QStyleFactory.create(app.style().objectName())
        if base is not None:
            app.setStyle(ActiveIndicatorStyle(base))


def _style_hints() -> QtGui.QStyleHints:
    return QtGui.QGuiApplication.styleHints()


def apply_theme_choice(choice: str) -> None:
    theme = palette_theme(choice)
    if theme is None:
        _apply_color_scheme(choice)
    else:
        _apply_palette_theme(choice, theme.dark)
    _refresh_style_sheet_palettes()


def _apply_color_scheme(choice: str) -> None:
    scheme = _COLOR_SCHEMES.get(choice)
    if scheme is None:
        _style_hints().unsetColorScheme()
        choice = Config.THEME_SYSTEM
    else:
        _style_hints().setColorScheme(scheme)
    if _ThemeState.palette_set:
        QtWidgets.QApplication.setPalette(QtGui.QPalette())
        _ThemeState.palette_set = False
    _ThemeState.choice = choice


def _apply_palette_theme(choice: str, dark: bool) -> None:
    _style_hints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    palette = build_palette(choice)
    if not (_ThemeState.palette_set and QtWidgets.QApplication.palette() == palette):
        QtWidgets.QApplication.setPalette(palette)
    _ThemeState.palette_set = True
    _ThemeState.choice = choice


def _live_widgets() -> list[QtWidgets.QWidget]:
    collecting = gc.isenabled()
    gc.disable()
    try:
        return QtWidgets.QApplication.allWidgets()
    finally:
        if collecting:
            gc.enable()


def _refresh_style_sheet_palettes() -> None:
    for widget in _live_widgets():
        style_sheet = widget.styleSheet()
        if style_sheet:
            widget.setStyleSheet(style_sheet)


def current_theme_choice() -> str:
    return _ThemeState.choice


def current_theme_scheme() -> str:
    theme = palette_theme(_ThemeState.choice)
    if theme is None:
        return _ThemeState.choice
    return Config.THEME_DARK if theme.dark else Config.THEME_LIGHT


def _get_window_color_from_palette(widget: QtWidgets.QWidget) -> QtGui.QColor:
    return widget.palette().color(QtGui.QPalette.ColorRole.Window)


def _get_palette() -> QtGui.QPalette | None:
    app = QtWidgets.QApplication.instance()
    return app.palette() if app else None


def get_app_window_color() -> QtGui.QColor:
    palette = _get_palette()
    if palette:
        return palette.color(QtGui.QPalette.ColorRole.Window)
    return QtGui.QColor(240, 240, 240)


def get_app_window_text_color() -> QtGui.QColor:
    palette = _get_palette()
    if palette:
        return palette.color(QtGui.QPalette.ColorRole.WindowText)
    return QtGui.QColor(0, 0, 0)


def get_app_disabled_text_color() -> QtGui.QColor:
    palette = _get_palette()
    if palette:
        return palette.color(
            QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Text
        )
    return QtGui.QColor(120, 120, 120)


_ERROR_TEXT_ON_LIGHT = QtGui.QColor(176, 0, 32)
_ERROR_TEXT_ON_DARK = QtGui.QColor(255, 138, 128)


def get_app_error_text_color(
    background: QtGui.QColor | None = None,
) -> QtGui.QColor:
    if background is None:
        palette = _get_palette()
        background = (
            palette.color(QtGui.QPalette.ColorRole.Base)
            if palette
            else QtGui.QColor(255, 255, 255)
        )
    if background.lightnessF() < _DARK_BACKGROUND_LIGHTNESS:
        return QtGui.QColor(_ERROR_TEXT_ON_DARK)
    return QtGui.QColor(_ERROR_TEXT_ON_LIGHT)


def get_app_mid_color() -> QtGui.QColor:
    palette = _get_palette()
    if palette:
        return palette.color(QtGui.QPalette.ColorRole.Mid)
    return QtGui.QColor(120, 120, 120)


def get_dialog_header_font() -> QtGui.QFont:
    font = QtGui.QFont()
    font.setPointSize(DIALOG_HEADER_FONT_SIZE)
    font.setWeight(QtGui.QFont.Weight.Bold)
    return font


def get_splash_title_font() -> QtGui.QFont:
    font = QtGui.QFont()
    font.setPointSize(SPLASH_TITLE_FONT_SIZE)
    font.setBold(True)
    return font


def get_splash_message_font() -> QtGui.QFont:
    font = QtGui.QFont()
    font.setPointSize(SPLASH_MESSAGE_FONT_SIZE)
    return font


def set_palette_background(
    widget: QtWidgets.QWidget, setter: Callable[[QtGui.QColor], None]
) -> None:
    window_color = _get_window_color_from_palette(widget)
    setter(window_color)
