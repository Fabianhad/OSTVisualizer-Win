import os
from typing import ClassVar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.license_view_model_dto import LicenseViewModelDto

_INK_COLOR_DELTA_MIN = 12


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _painted_x_bounds(widget):
    image = widget.grab().toImage()
    background = image.pixelColor(0, 0)
    min_x = image.width()
    max_x = -1
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            color_delta = (
                abs(color.red() - background.red())
                + abs(color.green() - background.green())
                + abs(color.blue() - background.blue())
            )
            if color.alpha() > 0 and color_delta > _INK_COLOR_DELTA_MIN:
                min_x = min(min_x, x)
                max_x = max(max_x, x)
    return min_x, max_x, image.width()


class FakeEventBus:
    def __init__(self):
        self.subscriptions = []
        self.unsubscriptions = []

    def subscribe(self, event_type, callback):
        self.subscriptions.append((event_type, callback))

    def unsubscribe(self, event_type, callback):
        self.unsubscriptions.append((event_type, callback))


class FakeIconProvider:
    def set_window_icon(self, _widget):
        pass


class FakeLicenseOrchestrator:
    def __init__(self, view_model=None):
        self._view_model = view_model or LicenseViewModelDto(has_license=False)

    def get_view_model(self):
        return self._view_model

    def has_valid_license(self):
        return False


class FakeProgressDialog:
    instances: ClassVar[list] = []
    result_code = QtWidgets.QDialog.DialogCode.Accepted

    def __init__(
        self,
        filename,
        task_fn,
        parent=None,
        reporter=None,
        label_text=None,
    ):
        self.filename = filename
        self.task_fn = task_fn
        self.parent = parent
        self.reporter = reporter
        self.label_text = label_text
        self.result = None
        self.error = None
        self.cleaned_up = False
        self.deleted = False
        self.exec_calls = 0
        self.cleanup_calls = 0
        self.delete_calls = 0
        self.messages = []
        if reporter is not None:
            reporter.progress.connect(self.messages.append)
        FakeProgressDialog.instances.append(self)

    def exec(self):
        self.exec_calls += 1
        self.result = self.task_fn()
        return self.result_code

    def cleanup(self):
        self.cleanup_calls += 1
        self.cleaned_up = True

    def deleteLater(self):
        self.delete_calls += 1
        self.deleted = True
