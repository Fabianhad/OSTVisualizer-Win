import logging

from ..interfaces.i_event_bus import IEventBus
from ..interfaces.i_shutdown_aware import IShutdownAware
from ..service_container import ServiceContainer


class LifecycleOrchestrator:
    def __init__(
        self,
        container: ServiceContainer,
        visualization_orchestrator,
        event_bus: IEventBus,
        logger: logging.Logger,
    ):
        self._container = container
        self._viz_orchestrator = visualization_orchestrator
        self.event_bus = event_bus
        self.logger = logger
        self._shutdown_performed = False
        self._app_controller = None

    def set_app_controller(self, app_controller) -> None:
        self._app_controller = app_controller

    def handle_license_expired(self, message: str | None = None) -> None:
        self._viz_orchestrator.close_realtime_visualization()

    def shutdown(self) -> None:
        if self._shutdown_performed:
            return
        self._perform_shutdown()

    def _perform_shutdown(self) -> None:
        self._shutdown_performed = True
        interrupts: list[BaseException] = []
        try:
            participants = self._container.get_by_interface(IShutdownAware)
        except Exception as exc:
            participants = []
            self.logger.error(
                "Error discovering shutdown participants: %s", exc, exc_info=True
            )
        except BaseException as exc:
            participants = []
            interrupts.append(exc)
        for participant in participants:
            try:
                participant.shutdown()
            except Exception as exc:
                self.logger.error(
                    "Error shutting down %s: %s", participant, exc, exc_info=True
                )
            except BaseException as exc:
                self._note_interrupt(interrupts, exc, f"shutting down {participant}")
        if self._app_controller:
            try:
                self._app_controller.cleanup()
            except Exception as exc:
                self.logger.error(
                    "Error cleaning up application controller: %s", exc, exc_info=True
                )
            except BaseException as exc:
                self._note_interrupt(
                    interrupts, exc, "cleaning up application controller"
                )
        self._app_controller = None
        self._container = None
        self._viz_orchestrator = None
        self.event_bus = None
        if interrupts:
            raise interrupts[0]

    def _note_interrupt(
        self, interrupts: list[BaseException], exc: BaseException, stage: str
    ) -> None:
        if not interrupts:
            interrupts.append(exc)
            return
        self.logger.error(
            "%s while %s after %s; the original %s is re-raised",
            type(exc).__name__,
            stage,
            type(interrupts[0]).__name__,
            type(interrupts[0]).__name__,
            exc_info=exc,
        )
