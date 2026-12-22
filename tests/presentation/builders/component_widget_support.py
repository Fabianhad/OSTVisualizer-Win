from ost_visualizer.presentation.components.settings_bar import SettingsBar
from tests.helpers.workspace_state import with_workspace_state

SettingsBar = with_workspace_state(SettingsBar)


class _AllowPageSettingsAccess:
    @staticmethod
    def is_allowed(_feature):
        return True
