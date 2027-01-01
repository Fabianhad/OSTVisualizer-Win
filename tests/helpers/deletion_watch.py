from PySide6 import QtCore


class DeletionWatch(QtCore.QObject):
    """Notes and stops the deletion of an object: an early one fails, not crashes."""

    def __init__(self, watched):
        super().__init__()
        self.deleted = False
        self._watched = watched
        watched.installEventFilter(self)

    def eventFilter(self, _watched, event):
        if event.type() != QtCore.QEvent.Type.DeferredDelete:
            return False
        self.deleted = True
        return True

    def run_events_as_an_open_message(self):
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(0, loop.quit)
        loop.exec()
        self._watched.removeEventFilter(self)
