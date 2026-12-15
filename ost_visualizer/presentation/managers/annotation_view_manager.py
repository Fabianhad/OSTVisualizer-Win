from typing import Unpack

from ...application.interfaces.i_annotation_view_manager import IAnnotationViewManager
from ..utils.keyword_options import reject_unknown_options
from ..windows.annotation_view_window import AnnotationViewWindow
from .detached_page_view_manager import (
    DetachedPageViewManager,
    DetachedPageViewManagerOptions,
)


class QtAnnotationViewManager(DetachedPageViewManager, IAnnotationViewManager):
    def __init__(
        self,
        event_bus,
        icon_provider,
        repository,
        project_data,
        config_model,
        coord_factory,
        color_service,
        infrastructure_provider,
        ui_access_manager,
        **options: Unpack[DetachedPageViewManagerOptions],
    ):
        reject_unknown_options(
            "QtAnnotationViewManager.__init__", options, DetachedPageViewManagerOptions
        )
        super().__init__(
            event_bus=event_bus,
            icon_provider=icon_provider,
            repository=repository,
            project_data=project_data,
            config_model=config_model,
            coord_factory=coord_factory,
            color_service=color_service,
            infrastructure_provider=infrastructure_provider,
            ui_access_manager=ui_access_manager,
            window_factory=AnnotationViewWindow,
            **options,
        )
