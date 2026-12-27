from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)


class RecordedSaves:
    """The coordinator's real answers to a failed commit; the reload is recorded."""

    save_or_reload = UIEventCoordinator.save_or_reload
    save_for_dialog = UIEventCoordinator.save_for_dialog

    def __init__(self):
        self.reloads = []
        self.notices = []

    def recover_uncertain_save(self, file_path, show=None):
        self.reloads.append(file_path)
        tell = show or self.notices.append
        tell(UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE)
