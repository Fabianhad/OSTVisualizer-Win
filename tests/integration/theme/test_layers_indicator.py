import subprocess
import sys
import unittest
from types import SimpleNamespace

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete

from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.presentation.components.layers_sidebar import BidLayersSidebar
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT


def _layers_option(widget):
    result = QtWidgets.QStyleOptionButton()
    widget.initStyleOption(result)
    return result


def _layers_indicator(widget):
    opt = _layers_option(widget)
    rect = widget.style().subElementRect(
        QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator, opt, widget
    )
    return widget.grab(rect).toImage()


def _build_layers_window(rig):
    window = QtWidgets.QMainWindow()
    central = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(central)
    sidebar = BidLayersSidebar(central)
    sidebar.load_layers(
        [BidLayer(uid="1", bid_uid="1", name="Layer", show=True, sequence=1)]
    )
    layout.addWidget(sidebar)
    ordinary = QtWidgets.QCheckBox("Unrelated", central)
    layout.addWidget(ordinary)
    window.setCentralWidget(central)
    window.resize(360, 260)
    window.show()
    dialog = QtWidgets.QDialog(window)
    dialog_layout = QtWidgets.QVBoxLayout(dialog)
    dialog_box = QtWidgets.QCheckBox("Dialog option", dialog)
    dialog_layout.addWidget(dialog_box)
    box = sidebar._checkboxes[0]
    toggles = []
    sidebar.set_toggle_callback(lambda *args: toggles.append(args))
    rig.window = window
    rig.sidebar = sidebar
    rig.ordinary = ordinary
    rig.dialog = dialog
    rig.box = box
    rig.toggles = toggles


def _check_dialog_activation_cycle(rig, enabled, state, modal):
    app = rig.app
    check = rig.check
    window = rig.window
    dialog = rig.dialog
    box = rig.box
    ordinary = rig.ordinary
    style = rig.style
    dark = rig.dark
    # Set Qt's activation synchronously, without depending on the
    # desktop focus policy, sleeps, or draining the event queue.
    app.setActiveWindow(window)
    window.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
    box.setAttribute(QtCore.Qt.WidgetAttribute.WA_UnderMouse, False)
    ordinary.setAttribute(QtCore.Qt.WidgetAttribute.WA_UnderMouse, False)
    check.assertTrue(window.isActiveWindow())
    before = _layers_indicator(box)
    ordinary_before = _layers_indicator(ordinary)
    ordinary_palette = ordinary.palette()
    dialog.setModal(modal)
    dialog.show()
    app.setActiveWindow(dialog)
    check.assertFalse(window.isActiveWindow())
    check.assertTrue(dialog.isActiveWindow())
    check.assertEqual(box.isEnabled(), enabled)
    after = _layers_indicator(box)
    if not enabled:
        check.assertEqual(after, _layers_indicator(ordinary))
    if style == "fusion":
        check.assertEqual(
            before,
            after,
            f"Layers indicator changed: dark={dark}, enabled={enabled}, "
            f"state={state.name}, modal={modal}",
        )
    else:
        # A local Fusion policy must not alter Windows 11 rendering.
        check.assertEqual(after, _layers_indicator(ordinary))
    check.assertEqual(ordinary.palette(), ordinary_palette)
    if style == "fusion" and dark and enabled:
        check.assertNotEqual(ordinary_before, _layers_indicator(ordinary))
    dialog.close()
    app.setActiveWindow(window)
    window.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
    check.assertEqual(_layers_indicator(box), before)
    check.assertEqual(_layers_indicator(ordinary), ordinary_before)
    check.assertEqual(box.checkState(), state)
    check.assertEqual(ordinary.checkState(), state)


def _check_hover_and_focus_states(rig):
    check = rig.check
    window = rig.window
    for hovered in (False, True):
        for focused in (False, True):
            for widget in (rig.box, rig.ordinary):
                widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_UnderMouse, hovered)
                if focused:
                    widget.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
                else:
                    window.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
                opt = _layers_option(widget)
                standard = QtWidgets.QStyleOptionButton()
                QtWidgets.QCheckBox.initStyleOption(widget, standard)
                check.assertEqual(opt.state, standard.state)
                check.assertEqual(
                    bool(opt.state & QtWidgets.QStyle.StateFlag.State_MouseOver),
                    hovered,
                )
                check.assertEqual(
                    bool(opt.state & QtWidgets.QStyle.StateFlag.State_HasFocus),
                    focused,
                )


def _check_runtime_theme_change(rig):
    app = rig.app
    window = rig.window
    dialog = rig.dialog
    box = rig.box
    themed_images = []
    for scheme in (QtCore.Qt.ColorScheme.Light, QtCore.Qt.ColorScheme.Dark):
        app.styleHints().setColorScheme(scheme)
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.ApplicationPaletteChange
        )
        box.setAttribute(QtCore.Qt.WidgetAttribute.WA_UnderMouse, False)
        app.setActiveWindow(window)
        window.setFocus()
        active = _layers_indicator(box)
        themed_images.append(active)
        dialog.show()
        app.setActiveWindow(dialog)
        if rig.style == "fusion":
            rig.check.assertEqual(_layers_indicator(box), active)
        dialog.close()
    rig.check.assertNotEqual(themed_images[0], themed_images[1])


def _check_native_layers(style, dark):

    app = QtWidgets.QApplication(
        ["layers-theme", "-platform", "windows", "-style", style]
    )
    app.styleHints().setColorScheme(
        QtCore.Qt.ColorScheme.Dark if dark else QtCore.Qt.ColorScheme.Light
    )
    check = unittest.TestCase()
    rig = SimpleNamespace(app=app, check=check, style=style, dark=dark)
    _build_layers_window(rig)
    sidebar = rig.sidebar
    ordinary = rig.ordinary
    box = rig.box
    try:
        for enabled in (True, False):
            sidebar.set_interactive(enabled)
            ordinary.setEnabled(enabled)
            for state in QtCore.Qt.CheckState:
                box.setCheckState(state)
                ordinary.setCheckState(state)
                for modal in (False, True):
                    _check_dialog_activation_cycle(rig, enabled, state, modal)
        check.assertEqual(rig.toggles, [])
        sidebar.set_interactive(True)
        ordinary.setEnabled(True)
        app.setActiveWindow(rig.window)
        _check_hover_and_focus_states(rig)
        # Existing widgets must take fresh brushes after a runtime theme change.
        _check_runtime_theme_change(rig)
        check.assertEqual(rig.toggles, [])
    finally:
        delete(rig.dialog)
        delete(rig.window)


@skips.requires_windows
class LayersSidebarThemeTests(unittest.TestCase):
    def run_native_check(self, style, dark):
        env = isolated_child_environment(self, remove=("QT_STYLE_OVERRIDE",))
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "faulthandler",
                "-c",
                (
                    "from tests.integration.theme.test_layers_indicator import _check_native_layers; "
                    f"_check_native_layers({style!r}, {dark!r})"
                ),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fusion_dark_dialog_activation_and_indicator_states(self):
        self.run_native_check("fusion", True)

    def test_fusion_light_dialog_activation_and_indicator_states(self):
        self.run_native_check("fusion", False)

    def test_windows_11_dark_preserves_standard_checkbox_rendering(self):
        self.run_native_check("windows11", True)

    def test_windows_11_light_preserves_standard_checkbox_rendering(self):
        self.run_native_check("windows11", False)
