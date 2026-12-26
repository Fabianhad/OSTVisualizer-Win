import dataclasses
import logging
import os
import unittest
from typing import ClassVar
from unittest.mock import patch, sentinel

from ost_visualizer.infrastructure import providers

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.infrastructure.providers import RepositoryProvider


def _page_failed() -> RuntimeError:
    return RuntimeError("page failed")


class RecordingPdfRenderer:
    instances: ClassVar[list] = []
    open_result = True
    pages: ClassVar[list] = [(612.0, 792.0, "A1"), (1224.0, 864.0, "A2")]
    reported_page_count = None
    failing_page = None

    def __init__(self):
        self.closed = 0
        self.opened_path = None
        RecordingPdfRenderer.instances.append(self)

    def open(self, path):
        self.opened_path = path
        return RecordingPdfRenderer.open_result

    def page_count(self):
        if RecordingPdfRenderer.reported_page_count is not None:
            return RecordingPdfRenderer.reported_page_count
        return len(RecordingPdfRenderer.pages)

    def page_size(self, page_index):
        if page_index == RecordingPdfRenderer.failing_page:
            raise _page_failed()
        return RecordingPdfRenderer.pages[page_index][:2]

    def page_label(self, page_index):
        return RecordingPdfRenderer.pages[page_index][2]

    def close(self):
        self.closed += 1


class ProvidersPersistenceTests(unittest.TestCase):
    def _service_provider(self):
        RecordingPdfRenderer.instances = []
        RecordingPdfRenderer.open_result = True
        RecordingPdfRenderer.pages = [(612.0, 792.0, "A1"), (1224.0, 864.0, "A2")]
        RecordingPdfRenderer.reported_page_count = None
        RecordingPdfRenderer.failing_page = None
        patcher = patch.object(providers._ost_pdf, "PDFRenderer", RecordingPdfRenderer)
        patcher.start()
        self.addCleanup(patcher.stop)
        return providers.InfrastructureServiceProvider(
            logger=logging.getLogger("test"),
            callback_bridge_factory=lambda: None,
            database_session_registry=object(),
        )

    def test_a_page_that_cannot_be_read_keeps_its_place_without_a_size(self):
        service_provider = self._service_provider()
        RecordingPdfRenderer.failing_page = 0
        with self.assertLogs("test", level="ERROR") as captured:
            self.assertEqual(
                service_provider.get_pdf_page_sizes("bad.pdf"),
                [(0.0, 0.0, ""), (17.0, 12.0, "A2")],
            )
        self.assertIn("page 1 of the PDF bad.pdf", captured.output[0])
        self.assertIn("page failed", captured.output[0])
        (renderer,) = RecordingPdfRenderer.instances
        self.assertEqual(renderer.closed, 1)

    def test_pdf_page_size_renderer_closes_after_reading_inches_and_labels(self):
        service_provider = self._service_provider()
        sizes = service_provider.get_pdf_page_sizes("plans.pdf")
        self.assertEqual(sizes, [(8.5, 11.0, "A1"), (17.0, 12.0, "A2")])
        (renderer,) = RecordingPdfRenderer.instances
        self.assertEqual(renderer.opened_path, "plans.pdf")
        self.assertEqual(renderer.closed, 1)

    def test_pdf_page_size_renderer_reads_one_page_when_count_is_zero(self):
        service_provider = self._service_provider()
        RecordingPdfRenderer.pages = [(72.0, 144.0, "Only")]
        RecordingPdfRenderer.reported_page_count = 0
        with self.assertNoLogs("test", level="ERROR"):
            self.assertEqual(
                service_provider.get_pdf_page_sizes("empty-count.pdf"),
                [(1.0, 2.0, "Only")],
            )
        (renderer,) = RecordingPdfRenderer.instances
        self.assertEqual(renderer.closed, 1)

    def test_a_pdf_that_cannot_be_opened_at_all_gives_no_pages(self):
        service_provider = self._service_provider()
        with (
            patch.object(RecordingPdfRenderer, "open", side_effect=_page_failed()),
            self.assertLogs("test", level="ERROR") as captured,
        ):
            self.assertEqual(service_provider.get_pdf_page_sizes("bad.pdf"), [])
        self.assertIn("Failed to read PDF page sizes for bad.pdf", captured.output[0])
        (renderer,) = RecordingPdfRenderer.instances
        self.assertEqual(renderer.closed, 0)

    def test_pdf_page_size_renderer_not_closed_when_open_fails(self):
        service_provider = self._service_provider()
        RecordingPdfRenderer.open_result = False
        self.assertEqual(service_provider.get_pdf_page_sizes("locked.pdf"), [])
        (renderer,) = RecordingPdfRenderer.instances
        self.assertEqual(renderer.closed, 0)

    def test_infrastructure_provider_reuses_one_owned_default_connection_manager(self):
        class FalseyManager:
            def __bool__(self):
                return False

        explicit_manager = FalseyManager()
        descriptor_registry = object()
        credential_store = object()
        session_registry = object()
        service_provider = providers.InfrastructureServiceProvider(
            logger=logging.getLogger("test"),
            callback_bridge_factory=lambda: None,
            database_session_registry=session_registry,
            descriptor_registry=descriptor_registry,
            credential_store=credential_store,
        )
        with (
            patch.object(
                providers,
                "DatabaseProjectReader",
                autospec=True,
                side_effect=lambda *_args, **_kwargs: object(),
            ) as reader_type,
            patch.object(
                providers,
                "DatabaseProjectWriter",
                autospec=True,
                side_effect=lambda *_args, **_kwargs: object(),
            ) as writer_type,
        ):
            default_reader = service_provider.get_mdb_reader()
            self.assertIs(service_provider.get_mdb_reader(), default_reader)
            default_writer = service_provider.get_mdb_writer()
            self.assertIs(service_provider.get_mdb_writer(), default_writer)
            default_manager = reader_type.call_args_list[0].args[0]
            self.assertIsInstance(default_manager, providers.MdbConnectionManager)
            self.assertIs(writer_type.call_args_list[0].args[0], default_manager)
            explicit_reader = service_provider.get_mdb_reader(explicit_manager)
            explicit_writer = service_provider.get_mdb_writer(explicit_manager)
            self.assertIs(
                service_provider.get_mdb_reader(explicit_manager), explicit_reader
            )
            self.assertIs(
                service_provider.get_mdb_writer(explicit_manager), explicit_writer
            )
            self.assertIsNot(explicit_reader, default_reader)
            self.assertIsNot(explicit_writer, default_writer)
            self.assertIs(reader_type.call_args_list[1].args[0], explicit_manager)
            self.assertIs(writer_type.call_args_list[1].args[0], explicit_manager)
            self.assertEqual(reader_type.call_count, 2)
            self.assertEqual(writer_type.call_count, 2)
            for call in reader_type.call_args_list:
                self.assertEqual(call.args[1:], (descriptor_registry, credential_store))
                self.assertEqual(
                    call.kwargs["logger"].name, "test.DatabaseProjectReader"
                )
            for call in writer_type.call_args_list:
                self.assertEqual(
                    call.args[1:],
                    (descriptor_registry, credential_store, session_registry),
                )
                self.assertEqual(
                    call.kwargs["logger"].name, "test.DatabaseProjectWriter"
                )

    def test_default_connection_manager_is_owned_per_provider(self):
        def make_provider():
            return providers.InfrastructureServiceProvider(
                logger=logging.getLogger("test"),
                callback_bridge_factory=lambda: None,
                database_session_registry=object(),
                descriptor_registry=object(),
                credential_store=object(),
            )

        first, second = make_provider(), make_provider()
        with patch.object(
            providers,
            "DatabaseProjectReader",
            autospec=True,
            side_effect=lambda *_args, **_kwargs: object(),
        ) as reader_type:
            first.get_mdb_reader()
            second.get_mdb_reader()
        first_manager = reader_type.call_args_list[0].args[0]
        second_manager = reader_type.call_args_list[1].args[0]
        self.assertIsNot(first_manager, second_manager)


class ProvidersSqlCleanupTests(unittest.TestCase):
    def test_repository_uses_the_composed_database_reader(self):
        manager = object()
        reader = object()
        calls = []
        provider = RepositoryProvider(
            logging.getLogger("test"),
            project_reader_factory=lambda connection_manager: (
                calls.append(connection_manager) or reader
            ),
        )
        repository = provider.get_project_repository(manager)
        self.assertIs(repository.parser.parser, reader)
        self.assertEqual(calls, [manager])

    def test_repository_passes_no_manager_and_descriptor_registry_to_composition(self):
        reader = object()
        calls = []
        descriptor_registry = object()
        provider = RepositoryProvider(
            logging.getLogger("test"),
            descriptor_registry=descriptor_registry,
            project_reader_factory=lambda connection_manager: (
                calls.append(connection_manager) or reader
            ),
        )
        repository = provider.get_project_repository()
        self.assertIs(repository.parser.parser, reader)
        self.assertEqual(calls, [None])
        self.assertIs(repository._descriptor_registry, descriptor_registry)

    def test_repository_without_reader_factory_builds_mdb_reader_for_manager(self):
        manager = object()
        with patch.object(providers, "MdbReader", autospec=True) as reader_type:
            provider = RepositoryProvider(logging.getLogger("test"))
            repository = provider.get_project_repository(manager)
        reader_type.assert_called_once()
        self.assertIs(reader_type.call_args.kwargs["conn_manager"], manager)
        self.assertEqual(
            reader_type.call_args.kwargs["logger"].name,
            "test.FileManager.MdbFileParser",
        )
        self.assertIs(repository.parser.parser, reader_type.return_value)


class ProvidedObjectTests(unittest.TestCase):
    LOGGER = logging.getLogger("test")

    def _service_provider(self, **collaborators):
        return providers.InfrastructureServiceProvider(
            logger=self.LOGGER,
            callback_bridge_factory=lambda: sentinel.bridge,
            database_session_registry=sentinel.sessions,
            **{
                "descriptor_registry": sentinel.descriptors,
                "credential_store": sentinel.credentials,
                **collaborators,
            },
        )

    def _assert_builds(self, provider, method, arguments, class_name, expected):
        with (
            self.subTest(method=method),
            patch.object(providers, class_name, autospec=True) as created,
        ):
            self.assertIs(getattr(provider, method)(*arguments), created.return_value)
            created.assert_called_once_with(*expected[0], **expected[1])

    def test_repositories_log_below_the_logger_of_the_provider(self):
        with patch.object(providers, "HWIDGenerator", autospec=True) as hwid_generator:
            provider = RepositoryProvider(self.LOGGER)
        hwid_generator.assert_called_once_with(
            logger=logging.getLogger("test.HWIDGenerator")
        )
        self.assertIs(
            provider.get_hwid_provider(), hwid_generator.return_value.get_hwid
        )
        for method, class_name, logger_name in (
            (
                "get_config_repository",
                "JsonConfigRepository",
                "test.ConfigRepository",
            ),
            (
                "get_file_state_repository",
                "JsonFileStateRepository",
                "test.FileStateRepository",
            ),
            (
                "get_workspace_state_repository",
                "JsonWorkspaceStateRepository",
                "test.WorkspaceStateRepository",
            ),
            (
                "get_license_repository",
                "JsonLicenseRepository",
                "test.LicenseRepository",
            ),
            (
                "get_license_signature_verifier",
                "LicenseSignatureVerifier",
                "test.LicenseSignatureVerifier",
            ),
        ):
            self._assert_builds(
                provider,
                method,
                (),
                class_name,
                ((), {"logger": logging.getLogger(logger_name)}),
            )

    def test_project_repository_and_its_parser_have_their_own_loggers(self):
        provider = RepositoryProvider(
            self.LOGGER, project_reader_factory=lambda _manager: sentinel.reader
        )
        with (
            patch.object(providers, "MdbFileParser", autospec=True) as parser,
            patch.object(providers, "FileProjectRepository", autospec=True) as created,
        ):
            provider.get_project_repository()
        parser.assert_called_once_with(
            logger=logging.getLogger("test.FileManager.MdbFileParser"),
            parser=sentinel.reader,
        )
        created.assert_called_once_with(
            parser=parser.return_value,
            logger=logging.getLogger("test.FileManager.Repository"),
            descriptor_registry=None,
        )

    def test_services_are_built_from_the_given_arguments(self):
        provider = self._service_provider(message_notifier=sentinel.notifier)
        pdf_arguments = (
            sentinel.coordinates,
            sentinel.colors,
            sentinel.takeoffs,
            sentinel.units,
            sentinel.captions,
        )
        for method, arguments, class_name, expected in (
            ("get_takeoff_domain_service", (), "TakeoffDomainService", ()),
            ("get_uom_service", (), "UOMDomainService", ()),
            (
                "get_visualization_provider",
                (sentinel.takeoffs,),
                "VisualizationProvider",
                (sentinel.takeoffs,),
            ),
            (
                "get_coordinate_transformer_factory",
                (),
                "CoordinateTransformerFactory",
                (),
            ),
            ("get_color_service", (), "ColorService", ()),
            ("get_pdf_exporter", pdf_arguments, "PDFExporter", pdf_arguments),
            ("get_ost_exporter", (sentinel.units,), "OstExporter", (sentinel.units,)),
            (
                "get_osp_exporter",
                (sentinel.units, "2.0"),
                "OspExporter",
                (sentinel.units, "2.0", provider.get_ost_exporter),
            ),
            ("create_connection_manager", (), "MdbConnectionManager", ()),
            ("get_database_creator", (), "DatabaseCreator", ()),
            ("get_database_catalog", (), "SqlDatabaseCatalog", ()),
            ("get_sql_database_creator", (), "SqlDatabaseCreator", ()),
            (
                "get_database_permission_probe",
                (),
                "SqlDatabasePermissionProbe",
                (sentinel.descriptors, sentinel.credentials),
            ),
            ("get_default_working_dir", (), "get_default_working_dir", ()),
        ):
            self._assert_builds(provider, method, arguments, class_name, (expected, {}))
        for method, arguments, class_name, expected in (
            (
                "get_transaction_monitor",
                (),
                "TransactionMonitor",
                {"message_notifier": sentinel.notifier},
            ),
            (
                "create_license_validation_scheduler",
                (3600,),
                "LicenseValidationScheduler",
                {
                    "interval_seconds": 3600,
                    "logger": logging.getLogger("test.LicenseValidationScheduler"),
                },
            ),
        ):
            self._assert_builds(provider, method, arguments, class_name, ((), expected))

    def test_given_collaborators_are_handed_out_and_missing_ones_are_created(self):
        provider = self._service_provider(icon_provider=sentinel.icons)
        self.assertIs(provider.get_icon_provider(), sentinel.icons)
        self.assertIs(provider.get_thread_callback_bridge(), sentinel.bridge)
        self.assertIs(provider.get_credential_store(), sentinel.credentials)
        self.assertIs(provider.get_database_descriptor_registry(), sentinel.descriptors)
        with (
            patch.object(
                providers, "DatabaseDescriptorRegistry", autospec=True
            ) as registry,
            patch.object(providers, "WindowsCredentialStore", autospec=True) as store,
        ):
            provider = self._service_provider(
                descriptor_registry=None, credential_store=None
            )
        registry.assert_called_once_with()
        store.assert_called_once_with()
        self.assertIs(
            provider.get_database_descriptor_registry(), registry.return_value
        )
        self.assertIs(provider.get_credential_store(), store.return_value)

    def test_database_maintenance_serves_access_and_sql_databases(self):
        with (
            patch.object(
                providers, "DatabaseMaintenanceRouter", autospec=True
            ) as router,
            patch.object(providers, "MdbDatabaseMaintenance", autospec=True) as access,
            patch.object(providers, "SqlDatabaseMaintenance", autospec=True) as sql,
        ):
            maintenance = self._service_provider().get_database_maintenance(
                sentinel.manager
            )
        self.assertIs(maintenance, router.return_value)
        access.assert_called_once_with(sentinel.manager)
        router.assert_called_once_with(
            sentinel.descriptors, access.return_value, sql.return_value
        )

    def test_importers_write_through_the_writer_of_their_connection_manager(self):
        provider = self._service_provider()
        with (
            patch.object(
                providers.InfrastructureServiceProvider, "get_mdb_writer", autospec=True
            ) as get_writer,
            patch.object(providers, "OstImporter", autospec=True) as ost_importer,
            patch.object(providers, "OspImporter", autospec=True) as osp_importer,
        ):
            self.assertIs(
                provider.get_ost_importer(sentinel.manager), ost_importer.return_value
            )
            self.assertIs(
                provider.get_osp_importer(sentinel.other_manager),
                osp_importer.return_value,
            )
        self.assertEqual(
            [call.kwargs["conn_manager"] for call in get_writer.call_args_list],
            [sentinel.manager, sentinel.other_manager],
        )
        ost_importer.assert_called_with(get_writer.return_value)
        osp_importer.assert_called_once_with(ost_importer.return_value)

    def test_plan_view_renderers_share_one_page_cache(self):
        fields = {
            "page_cache": "PageCache",
            "rendering_service": "PDFRenderingService",
            "load_coordinator": "PageLoadStrategyService",
            "prefetch_coordinator": "PageRenderPrefetchCoordinator",
            "takeoff_renderer": "TakeoffRenderer",
            "annotation_renderer": "AnnotationItemRenderer",
            "linear_geometry": "LinearGeometry",
        }
        created = {}
        for field, class_name in fields.items():
            patcher = patch.object(providers, class_name, autospec=True)
            created[field] = patcher.start()
            self.addCleanup(patcher.stop)
        renderers = self._service_provider().create_plan_view_renderers(
            sentinel.coordinates, sentinel.colors
        )
        built = {field: getattr(renderers, field) for field in fields}
        self.assertEqual(
            {field.name for field in dataclasses.fields(renderers)}, set(fields)
        )
        self.assertEqual(
            built, {field: created[field].return_value for field in fields}
        )
        cache = built["page_cache"]
        created["page_cache"].assert_called_once_with()
        created["rendering_service"].assert_called_once_with(cache, num_workers=1)
        created["load_coordinator"].assert_called_once_with(cache)
        created["prefetch_coordinator"].assert_called_once_with(
            built["rendering_service"], built["load_coordinator"], cache
        )
        created["takeoff_renderer"].assert_called_once_with(
            sentinel.coordinates, sentinel.colors
        )
        created["annotation_renderer"].assert_called_once_with(sentinel.coordinates)

    def test_license_api_client_gets_the_windows_activation_identity(self):
        with (
            patch.object(providers, "LicenseApiClient", autospec=True) as client,
            patch.object(
                providers, "WindowsLicenseActivationIdentityProvider", autospec=True
            ) as identity,
        ):
            created = providers.ApiClientProvider(self.LOGGER).get_license_api_client()
        self.assertIs(created, client.return_value)
        client.assert_called_once_with(
            activation_identity_provider=identity.return_value,
            logger=logging.getLogger("test.LicenseApiClient"),
        )
