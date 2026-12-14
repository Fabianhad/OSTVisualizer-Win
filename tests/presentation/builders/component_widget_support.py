from ost_visualizer.presentation.components.page_settings_bar import PageSettingsBar
from tests.helpers.workspace_state import with_workspace_state

PageSettingsBar = with_workspace_state(PageSettingsBar)


class _AllowPageSettingsAccess:
    @staticmethod
    def is_allowed(_feature):
        return True
