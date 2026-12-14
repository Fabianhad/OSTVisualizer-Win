import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.presentation.components.page_settings_bar import (
    PageSettingsBar as MasterPageSettingsBar,
)
from ost_visualizer.presentation.dialogs.areas_dialog import (
    BidAreaPickerDialog as MasterBidAreaPickerDialog,
    BidAreasDialog as MasterBidAreasDialog,
)
from ost_visualizer.presentation.dialogs.condition_types_dialog import (
    ConditionTypesDialog as MasterConditionTypesDialog,
)
from ost_visualizer.presentation.dialogs.employees_dialog import (
    EmployeesDialog as MasterEmployeesDialog,
)
from ost_visualizer.presentation.dialogs.job_statuses_dialog import (
    JobStatusesDialog as MasterJobStatusesDialog,
)
from ost_visualizer.presentation.dialogs.layers_dialog import (
    LayersDialog as MasterLayersDialog,
)
from ost_visualizer.presentation.dialogs.open_files_dialog import (
    OpenFilesDialog as MasterOpenFilesDialog,
)
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassListDialog as MasterPayrollClassListDialog,
)
from tests.helpers.workspace_state import (
    with_workspace_state,
)

MasterBidAreaPickerDialog = with_workspace_state(MasterBidAreaPickerDialog)
MasterBidAreasDialog = with_workspace_state(MasterBidAreasDialog)
MasterConditionTypesDialog = with_workspace_state(MasterConditionTypesDialog)
MasterEmployeesDialog = with_workspace_state(MasterEmployeesDialog)
MasterJobStatusesDialog = with_workspace_state(MasterJobStatusesDialog)
MasterLayersDialog = with_workspace_state(MasterLayersDialog)
MasterOpenFilesDialog = with_workspace_state(MasterOpenFilesDialog)
MasterPageSettingsBar = with_workspace_state(MasterPageSettingsBar)
MasterPayrollClassListDialog = with_workspace_state(MasterPayrollClassListDialog)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class FakeIconProvider:
    def set_window_icon(self, _window):
        pass
