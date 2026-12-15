import ast
import functools
import importlib
import inspect
import os
import sys
import unittest
from pathlib import Path
from typing import TypeVar, get_args, get_origin, get_type_hints

from ost_visualizer.application.dtos.color_dtos import ColorWithOpacity
from ost_visualizer.application.interfaces.i_annotation_caption_resolver import (
    IAnnotationCaptionResolver,
)
from ost_visualizer.application.interfaces.i_collaboration_store import (
    ICollaborationStore,
)
from ost_visualizer.application.interfaces.i_color_service import IColorService
from ost_visualizer.application.interfaces.i_coordinate_transformer import (
    ICoordinateTransformer,
)
from ost_visualizer.application.interfaces.i_database_catalog import IDatabaseCatalog
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    IDatabaseMutationExecutor,
)
from ost_visualizer.application.interfaces.i_database_session_registry import (
    IDatabaseSessionRegistry,
)
from ost_visualizer.application.interfaces.i_entity_version_reader import (
    IEntityVersionReader,
)
from ost_visualizer.application.interfaces.i_html_renderer import IHtmlRenderer
from ost_visualizer.application.interfaces.i_infrastructure_service_provider import (
    IInfrastructureServiceProvider,
)
from ost_visualizer.application.interfaces.i_mdb_reader import IMdbReader
from ost_visualizer.application.interfaces.i_mdb_writer import IMdbWriter
from ost_visualizer.application.interfaces.i_osp_exporter import IOspExporter
from ost_visualizer.application.interfaces.i_ost_exporter import IOstExporter
from ost_visualizer.application.interfaces.i_page_load_strategy_service import (
    IPageLoadStrategyService,
)
from ost_visualizer.application.interfaces.i_page_rendering_service import (
    IPageRenderingService,
)
from ost_visualizer.application.interfaces.i_page_size_provider import IPageSizeProvider
from ost_visualizer.application.interfaces.i_pdf_exporter import IPDFExporter
from ost_visualizer.application.interfaces.i_remote_change_reader import (
    IRemoteChangeReader,
)
from ost_visualizer.application.interfaces.i_repository_provider import (
    IRepositoryProvider,
)
from ost_visualizer.application.interfaces.i_shutdown_aware import IShutdownAware
from ost_visualizer.application.interfaces.i_sql_database_creator import (
    ISqlDatabaseCreator,
)
from ost_visualizer.application.interfaces.i_thread_callback_bridge import (
    IThreadCallbackBridge,
)
from ost_visualizer.application.interfaces.i_uom_service import IUOMService
from ost_visualizer.application.interfaces.i_visualization_provider import (
    IVisualizationProvider,
)
from ost_visualizer.application.services.annotation_caption_resolver import (
    AnnotationCaptionResolver,
)
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.application.services.page_load_strategy_service import (
    PageLoadStrategyService,
)
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.uom_service_impl import UOMDomainService
from ost_visualizer.infrastructure.database.entity_version_reader import (
    DatabaseEntityVersionReader,
)
from ost_visualizer.infrastructure.database.schema_inspector_contract import (
    IDatabaseSchemaInspector,
)
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.infrastructure.providers import (
    InfrastructureServiceProvider,
    RepositoryProvider,
)
from ost_visualizer.infrastructure.sql.catalog import SqlDatabaseCatalog
from ost_visualizer.infrastructure.sql.collaboration_store import SqlCollaborationStore
from ost_visualizer.infrastructure.sql.database_creator import SqlDatabaseCreator
from ost_visualizer.infrastructure.sql.remote_change_reader import SqlRemoteChangeReader
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter
from ost_visualizer.infrastructure.visualization_provider import (
    VisualizationProvider,
    _HtmlRendererAdapter,
)
from ost_visualizer.presentation.interfaces.i_takeoff_renderer import ITakeoffRenderer
from ost_visualizer.presentation.interfaces.i_workspace_shell import IWorkspaceShell
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.utils.qt_callback_bridge import QtCallbackBridge
from ost_visualizer.presentation.visualization.exporters.osp_exporter import OspExporter
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import PDFExporter
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.renderers.takeoff_renderer import (
    TakeoffRenderer,
)
from ost_visualizer.presentation.visualization.pdf.services.pdf_rendering_service import (
    PDFRenderingService,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from ost_visualizer.presentation.visualization.utils.mesh import meshes_to_geometries

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.infrastructure.mdb.schema_compatibility import MdbSchemaInspector
from ost_visualizer.infrastructure.sql.write_schema import CurrentSqlWriteSchema

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _type_checking_block_holds_only_imports(module_name, unparse) -> TypeError:
    return TypeError(
        f"{module_name}: a TYPE_CHECKING block holds only imports, not {unparse!r}"
    )


def _call_shape(member):
    signature = inspect.signature(member)
    return tuple(
        (parameter.name, parameter.kind, parameter.default)
        for parameter in signature.parameters.values()
    )


def _public_methods(cls):
    return {
        name
        for name, member in inspect.getmembers(cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    }


def _type_shape(annotation):
    if isinstance(annotation, TypeVar):
        return TypeVar
    if isinstance(annotation, list):
        return tuple(_type_shape(item) for item in annotation)
    origin = get_origin(annotation)
    if origin is None:
        return annotation
    return origin, tuple(_type_shape(item) for item in get_args(annotation))


_REPOSITORY = Path(__file__).resolve().parents[2]
_PRODUCTION_PACKAGES = ("ost_visualizer", "sql_server", "tools")
_TYPE_CHECKING_TESTS = frozenset({"TYPE_CHECKING", "typing.TYPE_CHECKING"})


def _type_checking_blocks(module):
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    return [
        node
        for node in tree.body
        if isinstance(node, ast.If) and ast.unparse(node.test) in _TYPE_CHECKING_TESTS
    ]


def _imported_names(module, statement):
    if isinstance(statement, ast.Import):
        for alias in statement.names:
            if alias.asname is None:
                top = alias.name.partition(".")[0]
                yield top, importlib.import_module(top)
            else:
                yield alias.asname, importlib.import_module(alias.name)
        return
    if not isinstance(statement, ast.ImportFrom):
        raise _type_checking_block_holds_only_imports(
            module.__name__, ast.unparse(statement)
        )
    source = "." * statement.level + (statement.module or "")
    package = module.__name__ if hasattr(module, "__path__") else module.__package__
    origin = importlib.import_module(source, package)
    for alias in statement.names:
        try:
            value = getattr(origin, alias.name)
        except AttributeError:
            value = importlib.import_module(f"{origin.__name__}.{alias.name}")
        yield alias.asname or alias.name, value


@functools.cache
def _annotation_namespace(module_name):
    """The module's globals plus what its ``if TYPE_CHECKING:`` blocks import."""
    module = sys.modules[module_name]
    namespace = dict(vars(module))
    for block in _type_checking_blocks(module):
        for statement in block.body:
            namespace.update(_imported_names(module, statement))
    return namespace


def _type_hints(member):
    return get_type_hints(member, globalns=_annotation_namespace(member.__module__))


def _hint_shapes(member):
    return {
        name: _type_shape(annotation)
        for name, annotation in _type_hints(member).items()
    }


def _production_module_names():
    for package in _PRODUCTION_PACKAGES:
        for path in sorted((_REPOSITORY / package).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            parts = path.relative_to(_REPOSITORY).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            yield ".".join(parts)


def _annotated_members(module):
    """(qualified name, annotation owner, class namespace) for what the module defines."""
    for value in list(vars(module).values()):
        if getattr(value, "__module__", None) != module.__name__:
            continue
        if inspect.isclass(value):
            yield from _class_members(value)
        elif inspect.isfunction(value):
            yield value.__qualname__, value, None


def _class_members(cls):
    yield (
        cls.__qualname__,
        _annotation_probe(inspect.get_annotations(cls)),
        dict(vars(cls)),
    )
    for attribute in list(vars(cls).values()):
        value = (
            attribute.__func__
            if isinstance(attribute, (staticmethod, classmethod))
            else attribute
        )
        if isinstance(value, property):
            for accessor in (value.fget, value.fset, value.fdel):
                if inspect.isfunction(accessor):
                    yield accessor.__qualname__, accessor, None
        elif inspect.isfunction(value):
            yield value.__qualname__, value, None
        elif inspect.isclass(value) and value.__module__ == cls.__module__:
            yield from _class_members(value)


def _annotation_probe(annotations):
    """A bare class carrying only these annotations, so ``ClassVar`` stays valid."""
    return type("AnnotationProbe", (), {"__annotations__": dict(annotations)})


def _unresolved(owner, namespace, class_namespace):
    try:
        get_type_hints(owner, globalns=namespace, localns=class_namespace)
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


class CaptionInterfaceContractTests(unittest.TestCase):
    def test_caption_resolver_call_shape_matches_implementation(self):
        self.assertEqual(
            _call_shape(IAnnotationCaptionResolver.resolve),
            _call_shape(AnnotationCaptionResolver.resolve),
        )

    def test_pdf_exporter_call_shape_and_progress_type_match(self):
        self.assertEqual(
            _call_shape(IPDFExporter.export),
            _call_shape(PDFExporter.export),
        )
        interface_progress = _type_hints(IPDFExporter.export)["on_progress"]
        implementation_progress = _type_hints(PDFExporter.export)["on_progress"]
        self.assertEqual(interface_progress, implementation_progress)

    def test_archive_exporter_progress_contracts_match_implementations(self):
        for interface, implementation in (
            (IOstExporter, OstExporter),
            (IOspExporter, OspExporter),
        ):
            self.assertEqual(
                _call_shape(interface.export),
                _call_shape(implementation.export),
            )
            self.assertEqual(
                _type_hints(interface.export)["on_progress"],
                _type_hints(implementation.export)["on_progress"],
            )

    def test_uom_service_call_shapes_match_implementation(self):
        for name in (
            "calculate_bounding_box_inches",
            "calculate_net_area_sf",
            "calculate_condition_quantities",
        ):
            self.assertEqual(
                _call_shape(getattr(IUOMService, name)),
                _call_shape(getattr(UOMDomainService, name)),
                name,
            )


class ProviderInterfaceContractTests(unittest.TestCase):
    def test_html_renderer_contract_matches_its_adapter(self):
        self.assertEqual(
            _call_shape(IHtmlRenderer.render),
            _call_shape(_HtmlRendererAdapter.render),
        )
        self.assertEqual(
            _hint_shapes(IHtmlRenderer.render),
            _hint_shapes(_HtmlRendererAdapter.render),
        )

    def test_infrastructure_provider_public_methods_match_interface(self):
        interface_methods = _public_methods(IInfrastructureServiceProvider)
        # Positive control: the interface exposes ~27 methods (counted by hand).
        self.assertGreaterEqual(len(interface_methods), 20)
        self.assertEqual(
            interface_methods,
            _public_methods(InfrastructureServiceProvider),
        )

    def test_mdb_reader_cleanup_is_part_of_provider_contract(self):
        self.assertIn("close_connection", _public_methods(IMdbReader))
        self.assertEqual(
            _call_shape(IMdbReader.close_connection),
            _call_shape(MdbReader.close_connection),
        )

    def test_mdb_writer_corrected_member_types_match_implementation(self):
        for name in ("delete_annotations", "save_pay_classes", "update_condition"):
            interface_hints = _type_hints(getattr(IMdbWriter, name))
            implementation_hints = _type_hints(getattr(MdbWriter, name))
            self.assertEqual(interface_hints, implementation_hints, name)

    def test_database_writer_router_accepts_every_protocol_call_shape(self):
        writer_methods = _public_methods(IMdbWriter)
        # Positive control: IMdbWriter declares ~63 public methods; an empty
        # collection would make the loop below vacuous.
        self.assertGreaterEqual(len(writer_methods), 50)
        for name in writer_methods:
            with self.subTest(name=name):
                self.assertEqual(
                    _call_shape(getattr(IMdbWriter, name)),
                    _call_shape(getattr(DatabaseProjectWriter, name)),
                )

    def test_repository_provider_public_methods_match_interface(self):
        interface_methods = _public_methods(IRepositoryProvider)
        self.assertIn("get_license_signature_verifier", interface_methods)
        self.assertEqual(
            interface_methods,
            _public_methods(RepositoryProvider),
        )
        self.assertEqual(
            _type_hints(IRepositoryProvider.get_license_signature_verifier)["return"],
            _type_hints(RepositoryProvider.get_license_signature_verifier)["return"],
        )


class CollaborationInterfaceContractTests(unittest.TestCase):
    def test_collaboration_protocol_call_shapes_match_implementations(self):
        pairs = (
            (ICollaborationStore, SqlCollaborationStore),
            (IDatabaseMutationExecutor, DatabaseProjectWriter),
            (IDatabaseSessionRegistry, DatabaseSessionRegistry),
            (IEntityVersionReader, DatabaseEntityVersionReader),
            (IRemoteChangeReader, SqlRemoteChangeReader),
            (IDatabaseCatalog, SqlDatabaseCatalog),
            (ISqlDatabaseCreator, SqlDatabaseCreator),
            (IThreadCallbackBridge, QtCallbackBridge),
        )
        compared = 0
        for interface, implementation in pairs:
            implementation_methods = _public_methods(implementation)
            interface_methods = _public_methods(interface)
            # Positive control: every protocol declares at least one method.
            self.assertTrue(interface_methods, interface.__name__)
            for name in interface_methods:
                compared += 1
                self.assertIn(name, implementation_methods)
                self.assertEqual(
                    _call_shape(getattr(interface, name)),
                    _call_shape(getattr(implementation, name)),
                    f"{implementation.__name__}.{name}",
                )
                self.assertEqual(
                    _hint_shapes(getattr(interface, name)),
                    _hint_shapes(getattr(implementation, name)),
                    f"{implementation.__name__}.{name} annotations",
                )
        # The eight protocols declare 30 public methods between them.
        self.assertGreaterEqual(compared, 25)

    def test_phase4_implementation_contracts_are_fully_annotated(self):
        members = (
            DatabaseProjectWriter.execute,
            SqlProjectWriter.execute,
            QtCallbackBridge.dispatch,
        )
        for member in members:
            signature = inspect.signature(member)
            self.assertIsNot(signature.return_annotation, inspect.Signature.empty)
            for parameter in signature.parameters.values():
                if parameter.name == "self":
                    continue
                self.assertIsNot(
                    parameter.annotation,
                    inspect.Signature.empty,
                    f"{member.__qualname__}.{parameter.name}",
                )


class InterfaceShapeContractTests(unittest.TestCase):
    def test_takeoff_renderer_color_map_contract_matches_runtime_values(self):
        for member in (
            ITakeoffRenderer.create_all_path_items,
            TakeoffRenderer.create_all_path_items,
        ):
            color_map = _type_hints(member)["color_map"]
            self.assertEqual(get_origin(color_map), dict)
            self.assertEqual(get_args(color_map), (str, ColorWithOpacity))

    def test_coordinate_class_helpers_are_static_in_contract_and_implementation(self):
        for name in ("parse_position", "ost_to_pdf_coordinates"):
            self.assertIsInstance(
                inspect.getattr_static(ICoordinateTransformer, name), staticmethod
            )
            self.assertIsInstance(
                inspect.getattr_static(OSTCoordinateSystem, name), staticmethod
            )

    def test_color_helpers_are_instance_methods_in_contract_and_implementation(self):
        for name in ("int_to_hex", "hex_to_rgb_int", "hex_to_rgb", "parse_hex_color"):
            self.assertTrue(
                inspect.isfunction(inspect.getattr_static(IColorService, name))
            )
            self.assertTrue(
                inspect.isfunction(inspect.getattr_static(ColorService, name))
            )

    def test_workspace_window_defaults_match_implementation(self):
        for name in ("set_annotation_window_visible", "set_view_window_visible"):
            interface_default = (
                inspect.signature(getattr(IWorkspaceShell, name))
                .parameters["initial_is_maximized"]
                .default
            )
            implementation_default = (
                inspect.signature(getattr(MainWindow, name))
                .parameters["initial_is_maximized"]
                .default
            )
            self.assertIsNot(interface_default, inspect.Parameter.empty, name)
            self.assertEqual(interface_default, implementation_default, name)

    def test_shutdown_contract_has_no_fallback_implementation(self):
        source = inspect.getsource(IShutdownAware.shutdown)
        # Positive control: the inspected source is the contract method.
        self.assertIn("def shutdown(", source)
        self.assertNotIn("NotImplementedError", source)


class PageInterfaceContractTests(unittest.TestCase):
    def test_page_size_return_contract_matches_cache(self):
        self.assertEqual(
            _type_hints(IPageSizeProvider.get_page_size)["return"],
            _type_hints(PageCache.get_page_size)["return"],
        )

    def test_pending_page_data_accepts_the_declared_strategy_protocol(self):
        self.assertEqual(
            _type_hints(IPageLoadStrategyService.create_pending_page_data)["strategy"],
            _type_hints(PageLoadStrategyService.create_pending_page_data)["strategy"],
        )

    def test_page_renderer_shutdown_and_callback_bridge_return_none(self):
        for interface_member, implementation_member in (
            (IPageRenderingService.shutdown, PDFRenderingService.shutdown),
            (IThreadCallbackBridge.request_callback, QtCallbackBridge.request_callback),
        ):
            interface_return = _type_hints(interface_member)["return"]
            self.assertIs(interface_return, type(None))
            self.assertIs(
                _type_hints(implementation_member)["return"], interface_return
            )


class InterfaceContractsSqlCleanupTests(unittest.TestCase):
    def test_sql_and_access_schemas_implement_every_shared_write_contract(self):
        contract_methods = _public_methods(IDatabaseSchemaInspector)
        # Positive control: the shared contract declares these nine methods.
        self.assertEqual(
            contract_methods,
            {
                "table_exists",
                "column_exists",
                "get_columns",
                "log_optional_write_skip",
                "optional_column",
                "optional_table_missing",
                "order_by_existing",
                "require_column",
                "require_table",
            },
        )
        for implementation in (CurrentSqlWriteSchema, MdbSchemaInspector):
            for name in sorted(contract_methods):
                with self.subTest(implementation=implementation.__name__, name=name):
                    member = getattr(implementation, name)
                    self.assertTrue(callable(member))
                    self.assertEqual(
                        _call_shape(IDatabaseSchemaInspector.__dict__[name]),
                        _call_shape(member),
                    )
                    self.assertEqual(
                        _hint_shapes(IDatabaseSchemaInspector.__dict__[name]),
                        _hint_shapes(member),
                    )


class VisualizationProviderContractTests(unittest.TestCase):
    def test_mesh_conversion_accepts_the_contract_mesh_type_at_every_layer(self):
        expected = _type_hints(IVisualizationProvider.convert_meshes_to_geometries)[
            "meshes"
        ]
        self.assertEqual(
            _type_hints(VisualizationProvider.convert_meshes_to_geometries)["meshes"],
            expected,
        )
        self.assertEqual(_type_hints(meshes_to_geometries)["meshes"], expected)


class AnnotationResolutionContractTests(unittest.TestCase):
    """Every annotation in production code resolves at runtime, including names
    a module imports only under ``if TYPE_CHECKING:``."""

    def test_every_production_annotation_resolves(self):
        failures = []
        modules = resolved = 0
        for module_name in _production_module_names():
            module = importlib.import_module(module_name)
            modules += 1
            namespace = _annotation_namespace(module_name)
            for qualname, owner, class_namespace in _annotated_members(module):
                problem = _unresolved(owner, namespace, class_namespace)
                if problem is None:
                    resolved += 1
                else:
                    failures.append(f"{module_name}.{qualname}: {problem}")
        self.assertEqual(failures, [])
        # Positive control: about 690 modules and 12,500 annotated members.
        self.assertGreater(modules, 600)
        self.assertGreater(resolved, 10_000)

    def test_type_checking_imports_reach_the_resolution_namespace(self):
        checked = 0
        for module_name in _production_module_names():
            module = importlib.import_module(module_name)
            for block in _type_checking_blocks(module):
                for statement in block.body:
                    for name, value in _imported_names(module, statement):
                        checked += 1
                        self.assertIs(
                            _annotation_namespace(module_name)[name],
                            value,
                            f"{module_name}: {name}",
                        )
        self.assertGreater(checked, 0)

    def test_an_annotation_naming_nothing_imported_is_reported(self):
        owner = _annotation_probe({"value": "NotImportedAnywhere"})
        problem = _unresolved(owner, _annotation_namespace(__name__), None)
        self.assertEqual(
            problem, "NameError: name 'NotImportedAnywhere' is not defined"
        )
