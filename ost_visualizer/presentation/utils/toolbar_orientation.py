from PySide6 import QtCore, QtWidgets

from ..config import VIEWER_VERTICAL_COMBO_WIDTH

_NO_MAXIMUM_WIDTH = 16777215


def fit_combo_to_orientation(
    combo: QtWidgets.QComboBox,
    orientation: QtCore.Qt.Orientation,
    horizontal_minimum: int,
) -> None:
    if orientation == QtCore.Qt.Orientation.Vertical:
        combo.setFixedWidth(VIEWER_VERTICAL_COMBO_WIDTH)
        return
    combo.setMinimumWidth(horizontal_minimum)
    combo.setMaximumWidth(_NO_MAXIMUM_WIDTH)
