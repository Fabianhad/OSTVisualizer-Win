import base64
import logging
import unittest
from types import SimpleNamespace

from ost_visualizer.application.builders.annotation_view_builder import (
    AnnotationViewBuilder,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.service_container import ServiceContainer
from ost_visualizer.domain.entities.workspace_state import (
    WorkspaceState,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus


class AnnotationViewBuilderTests(unittest.TestCase):
    def test_builder_wires_separate_annotation_and_view_window_state_providers(self):
        workspace_state = WorkspaceState()
        workspace_state.detached_windows.annotation_view.geometry_b64 = (
            base64.b64encode(b"annotation-geometry").decode("ascii")
        )
        workspace_state.detached_windows.view_window.geometry_b64 = base64.b64encode(
            b"view-geometry"
        ).decode("ascii")
        container = ServiceContainer()
        model = SimpleNamespace(state=workspace_state)
        container.register_instance("workspace_state_model", model)
        builder = AnnotationViewBuilder(
            container=container,
            event_bus=EventBus(),
            view_manager_factory=lambda **_options: object(),
            repository_factory=object,
        )
        annotation_provider = builder._saved_window_state_provider("annotation")
        view_provider = builder._saved_window_state_provider("view")
        self.assertIs(
            annotation_provider(), workspace_state.detached_windows.annotation_view
        )
        self.assertIs(view_provider(), workspace_state.detached_windows.view_window)
        model.state = WorkspaceState()
        self.assertIs(
            annotation_provider(), model.state.detached_windows.annotation_view
        )
        self.assertIs(view_provider(), model.state.detached_windows.view_window)
        self.assertIsNone(builder._saved_window_state_provider("main"))

    def test_builder_injects_canonical_access_owner_into_detached_managers(self):
        access_manager = object()
        services = {
            "project_data_service": object(),
            "config_model": object(),
            "icon_provider": object(),
            "main_window": object(),
            "ui_access_manager": access_manager,
            "project_write_service": object(),
            "annotation_write_service": object(),
        }
        container = ServiceContainer()
        for name, value in services.items():
            container.register_instance(name, value)
        factory_calls = []
        managers = {}
        repositories = []

        def make_manager(**options):
            factory_calls.append(options)
            manager = object()
            managers[options["view_kind"]] = manager
            return manager

        def make_repository():
            repository = object()
            repositories.append(repository)
            return repository

        event_bus = EventBus()
        builder = AnnotationViewBuilder(
            container=container,
            event_bus=event_bus,
            view_manager_factory=make_manager,
            repository_factory=make_repository,
        )
        builder.build()
        self.addCleanup(container.get("annotation_view_event_handler").shutdown)
        self.assertEqual(factory_calls, [])
        use_case = container.get("open_annotation_view_use_case")
        self.assertIs(container.get("open_annotation_view_use_case"), use_case)
        self.assertEqual(len(repositories), 2)
        self.assertEqual(
            [options["view_kind"] for options in factory_calls],
            ["annotation", "view", "main"],
        )
        for options in factory_calls:
            with self.subTest(view_kind=options["view_kind"]):
                self.assertIs(options["event_bus"], event_bus)
                self.assertIs(
                    options["project_data_service"], services["project_data_service"]
                )
                self.assertIs(options["parent_window"], services["main_window"])
                self.assertIs(options["icon_provider"], services["icon_provider"])
                self.assertIs(options["config_model"], services["config_model"])
                self.assertIs(
                    options["ui_access_manager"],
                    None if options["view_kind"] == "main" else access_manager,
                )
                self.assertIsNone(options["saved_window_state_provider"])
        self.assertIs(factory_calls[0]["repository"], repositories[0])
        self.assertIs(factory_calls[1]["repository"], repositories[1])
        self.assertIsNone(factory_calls[2]["repository"])
        self.assertIs(
            factory_calls[0]["write_service"], services["project_write_service"]
        )
        self.assertIs(
            factory_calls[0]["annotation_write_service"],
            services["annotation_write_service"],
        )
        self.assertIsNone(factory_calls[1]["write_service"])
        self.assertIsNone(factory_calls[2]["write_service"])
        self.assertIsNone(factory_calls[1]["annotation_write_service"])
        self.assertIsNone(factory_calls[2]["annotation_write_service"])
        self.assertIs(use_case.view_manager, managers["annotation"])
        self.assertIs(use_case.view_window_manager, managers["view"])
        self.assertIs(use_case.main_view_manager, managers["main"])
        self.assertIs(use_case.project_data, services["project_data_service"])
        self.assertIs(use_case.config_model, services["config_model"])


class AnnotationViewBuilderLoggingAndFallbackTests(unittest.TestCase):
    def build(self, with_main_window):

        services = {
            "project_data_service": object(),
            "config_model": object(),
            "icon_provider": object(),
            "ui_access_manager": object(),
            "project_write_service": object(),
            "annotation_write_service": object(),
        }
        if with_main_window:
            services["main_window"] = object()
        container = ServiceContainer()
        for name, value in services.items():
            container.register_instance(name, value)
        calls = []
        bus = EventBus()
        parent = logging.getLogger("view-builder-test")
        builder = AnnotationViewBuilder(
            container=container,
            event_bus=bus,
            view_manager_factory=lambda **options: calls.append(options) or object(),
            repository_factory=object,
            logger=parent,
        )
        builder.build()
        handler = container.get("annotation_view_event_handler")
        self.addCleanup(handler.shutdown)
        for name in (
            "annotation_view_manager",
            "view_window_manager",
            "main_hotlink_view_manager",
        ):
            container.get(name)
        return container, calls, handler, parent

    def test_children_are_given_named_child_loggers_of_the_builder_logger(self):
        _container, calls, handler, _parent = self.build(True)
        self.assertEqual(
            {call["logger"].name for call in calls}, {"view-builder-test.ViewManager"}
        )
        self.assertEqual(
            handler.logger.name, "view-builder-test.AnnotationViewEventHandler"
        )

    def test_the_event_handler_is_started_and_registered_by_build(self):
        container, _calls, handler, _parent = self.build(True)
        self.assertIs(handler._subscribed, True)
        self.assertIs(container.get("annotation_view_event_handler"), handler)

    def test_without_a_main_window_the_managers_get_no_parent_window(self):
        _container, calls, _handler, _parent = self.build(False)
        self.assertEqual(len(calls), 3)
        for options in calls:
            self.assertIsNone(options["parent_window"])

    def test_the_default_logger_is_the_module_logger(self):
        builder = AnnotationViewBuilder(
            container=ServiceContainer(),
            event_bus=EventBus(),
            view_manager_factory=lambda **_options: object(),
            repository_factory=object,
        )
        self.assertEqual(
            builder.logger.name,
            "ost_visualizer.application.builders.annotation_view_builder",
        )


class AnnotationViewBuilderHotlinkWiringTests(unittest.TestCase):
    def test_a_hotlink_click_resolves_the_registered_open_view_use_case_at_click_time(
        self,
    ):

        container = ServiceContainer()
        bus = EventBus()
        builder = AnnotationViewBuilder(
            container=container,
            event_bus=bus,
            view_manager_factory=lambda **_options: object(),
            repository_factory=object,
        )
        builder.build()
        handler = container.get("annotation_view_event_handler")
        self.addCleanup(handler.shutdown)
        received = []
        container.register_instance(
            "open_annotation_view_use_case",
            SimpleNamespace(execute_from_hotlink=received.append),
        )
        bus.publish(
            AppEvents.HOTLINK_CLICKED,
            hotlink_uid="h",
            bid_page_uid="p",
            target_view_uid="v",
        )
        self.assertEqual([e.hotlink_uid for e in received], ["h"])
