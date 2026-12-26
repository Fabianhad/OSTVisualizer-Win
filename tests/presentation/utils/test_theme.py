import os
import unittest
from unittest.mock import Mock, call

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.presentation.utils.theme import (
    ActiveIndicatorStyle,
    apply_theme_choice,
    configure_application_style,
    current_theme_choice,
    get_app_error_text_color,
)

_SRGB_LINEAR_THRESHOLD = 0.03928


Element = QtWidgets.QStyle.PrimitiveElement
Group = QtGui.QPalette.ColorGroup
Role = QtGui.QPalette.ColorRole


class _Recorder(QtWidgets.QProxyStyle):
    def __init__(self, seen):
        super().__init__(QtWidgets.QStyleFactory.create("Fusion"))
        self.setObjectName("fusion")
        self._seen = seen

    def drawPrimitive(self, element, option, painter, widget=None):
        self._seen.append((element, option.palette.currentColorGroup(), option.state))
        super().drawPrimitive(element, option, painter, widget)


class ActiveIndicatorStyleTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.seen = []
        self.style = ActiveIndicatorStyle(_Recorder(self.seen))

    def draw(self, element, group):
        option = (
            QtWidgets.QStyleOptionViewItem()
            if element == Element.PE_IndicatorItemViewItemCheck
            else QtWidgets.QStyleOptionButton()
        )
        option.rect = QtCore.QRect(0, 0, 16, 16)
        option.state = QtWidgets.QStyle.StateFlag.State_On
        palette = QtGui.QPalette(self.app.palette())
        palette.setCurrentColorGroup(group)
        option.palette = palette
        image = QtGui.QImage(16, 16, QtGui.QImage.Format.Format_ARGB32)
        painter = QtGui.QPainter(image)
        self.style.drawPrimitive(element, option, painter)
        painter.end()
        return option

    def test_indicators_in_inactive_windows_draw_with_the_active_colours(self):
        for element in (
            Element.PE_IndicatorCheckBox,
            Element.PE_IndicatorRadioButton,
            Element.PE_IndicatorItemViewItemCheck,
        ):
            with self.subTest(element=element.name):
                self.seen.clear()
                option = self.draw(element, Group.Inactive)
                self.assertEqual(self.seen[0][:2], (element, Group.Active))
                self.assertEqual(option.palette.currentColorGroup(), Group.Inactive)

    def test_disabled_indicators_and_other_elements_are_left_alone(self):
        self.draw(Element.PE_IndicatorCheckBox, Group.Disabled)
        self.draw(Element.PE_FrameFocusRect, Group.Inactive)
        self.draw(Element.PE_IndicatorCheckBox, Group.Active)
        self.assertEqual(
            [(element, group) for element, group, _state in self.seen[:1]]
            + [(e, g) for e, g, _s in self.seen if e == Element.PE_FrameFocusRect][:1]
            + [(e, g) for e, g, _s in self.seen if g == Group.Active][:1],
            [
                (Element.PE_IndicatorCheckBox, Group.Disabled),
                (Element.PE_FrameFocusRect, Group.Inactive),
                (Element.PE_IndicatorCheckBox, Group.Active),
            ],
        )

    def test_the_wrapped_style_keeps_its_name_and_is_installed_once(self):
        self.assertEqual(self.style.objectName(), "fusion")
        previous = self.app.style().objectName()
        try:
            configure_application_style(self.app)
            installed = self.app.style()
            configure_application_style(self.app)
            self.assertIs(self.app.style(), installed)
            self.assertIsInstance(installed, ActiveIndicatorStyle)
            self.assertEqual(installed.objectName(), previous)
        finally:
            self.app.setStyle(previous)

    def test_only_the_old_windows_style_is_replaced_by_fusion(self):
        for platform, name, replaced in (
            ("windows", "windowsvista", True),
            ("windows", "WindowsVista", True),
            ("windows", "windows11", False),
            ("offscreen", "windowsvista", False),
        ):
            with self.subTest(platform=platform, style=name):
                style = QtWidgets.QCommonStyle()
                style.setObjectName(name)
                app = Mock()
                app.platformName.return_value = platform
                app.style.return_value = style
                configure_application_style(app)
                self.assertEqual(call("Fusion") in app.setStyle.mock_calls, replaced)

    def test_a_style_without_a_factory_name_is_left_unwrapped(self):
        previous = self.app.style().objectName()
        unnamed = QtWidgets.QCommonStyle()
        try:
            self.app.setStyle(unnamed)
            configure_application_style(self.app)
            self.assertIs(self.app.style(), unnamed)
        finally:
            self.app.setStyle(previous)


if __name__ == "__main__":
    unittest.main()


def _relative_luminance(color):
    def channel(value):
        value = value / 255.0
        return (
            value / 12.92
            if value <= _SRGB_LINEAR_THRESHOLD
            else ((value + 0.055) / 1.055) ** 2.4
        )

    return (
        0.2126 * channel(color.red())
        + 0.7152 * channel(color.green())
        + 0.0722 * channel(color.blue())
    )


def _contrast_ratio(first, second):
    lighter, darker = sorted(
        (_relative_luminance(first), _relative_luminance(second)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def _dark_palette():
    palette = QtGui.QPalette()
    for role, value in (
        (QtGui.QPalette.ColorRole.Window, "#2d2d2d"),
        (QtGui.QPalette.ColorRole.WindowText, "#f0f0f0"),
        (QtGui.QPalette.ColorRole.Base, "#1e1e1e"),
        (QtGui.QPalette.ColorRole.Text, "#f0f0f0"),
        (QtGui.QPalette.ColorRole.Button, "#3a3a3a"),
        (QtGui.QPalette.ColorRole.ButtonText, "#f0f0f0"),
    ):
        palette.setColor(role, QtGui.QColor(value))
    return palette


def _light_palette():
    palette = QtGui.QPalette()
    for role, value in (
        (QtGui.QPalette.ColorRole.Window, "#f0f0f0"),
        (QtGui.QPalette.ColorRole.WindowText, "#000000"),
        (QtGui.QPalette.ColorRole.Base, "#ffffff"),
        (QtGui.QPalette.ColorRole.Text, "#000000"),
        (QtGui.QPalette.ColorRole.Button, "#e0e0e0"),
        (QtGui.QPalette.ColorRole.ButtonText, "#000000"),
    ):
        palette.setColor(role, QtGui.QColor(value))
    return palette


class ErrorTextColorTests(unittest.TestCase):
    """The error text color follows the application palette and keeps a WCAG
    AA contrast (4.5:1) against the text background in light and dark."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        original = self.app.palette()
        self.addCleanup(lambda: self.app.setPalette(original))

    def test_the_color_contrasts_with_the_base_in_both_themes(self):

        for name, palette in (("light", _light_palette()), ("dark", _dark_palette())):
            with self.subTest(theme=name):
                self.app.setPalette(palette)
                color = get_app_error_text_color()
                base = palette.color(QtGui.QPalette.ColorRole.Base)
                self.assertGreaterEqual(_contrast_ratio(color, base), 4.5)
                self.assertGreater(color.red(), max(color.green(), color.blue()))

    def test_the_color_follows_a_theme_switch(self):

        self.app.setPalette(_light_palette())
        light = get_app_error_text_color().name()
        self.app.setPalette(_dark_palette())
        dark = get_app_error_text_color().name()
        self.assertNotEqual(light, dark)
        self.app.setPalette(_light_palette())
        self.assertEqual(get_app_error_text_color().name(), light)

    def test_an_explicit_background_chooses_the_matching_color(self):

        for background in ("#ffffff", "#1e1e1e", "#3c3c3c", "#e0e0e0"):
            with self.subTest(background=background):
                color = get_app_error_text_color(QtGui.QColor(background))
                self.assertGreaterEqual(
                    _contrast_ratio(color, QtGui.QColor(background)), 4.5
                )


class StyleSheetThemeTests(unittest.TestCase):
    """A widget with a style sheet keeps the palette Qt gave it when the sheet
    was applied, so every theme switch has to hand it the new one."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(apply_theme_choice, current_theme_choice())

    def test_widgets_with_a_style_sheet_follow_every_theme_switch(self):
        parent = QtWidgets.QWidget()
        self.addCleanup(parent.deleteLater)
        button = QtWidgets.QToolButton(parent)
        button.setStyleSheet("QToolButton { padding: 0px; }")
        menu = QtWidgets.QMenu(button)
        combo = QtWidgets.QFontComboBox(menu)
        parent.show()
        widgets = (button, menu, combo, combo.view())
        for theme in ("dracula", "github_light", "nord", "modern_light"):
            apply_theme_choice(theme)
            self.app.processEvents()
            expected = self.app.palette()
            for widget in widgets:
                for role in (Role.Window, Role.Base, Role.Text, Role.ButtonText):
                    with self.subTest(theme=theme, widget=type(widget), role=role):
                        self.assertEqual(
                            widget.palette().color(role).name(),
                            expected.color(role).name(),
                        )

    def test_the_style_sheet_itself_is_kept(self):
        widget = QtWidgets.QLabel()
        self.addCleanup(widget.deleteLater)
        sheet = "font-weight: 600;"
        widget.setStyleSheet(sheet)
        apply_theme_choice("nord")
        self.assertEqual(widget.styleSheet(), sheet)
