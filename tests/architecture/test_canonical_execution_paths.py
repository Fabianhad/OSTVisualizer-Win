import ast
import itertools
import unittest
from pathlib import Path

from ost_visualizer.application.dtos.mesh_geometry_dto import MeshSceneIdentity
from ost_visualizer.application.services.visualization_service import (
    VisualizationService,
)
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.coordinators.navigation_state_machine import (
    NavigationStateMachine,
)
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.coordinators.viewer_sync_coordinator import (
    ViewerSyncCoordinator,
)
from ost_visualizer.presentation.handlers.plan_view_action_handler import (
    PlanViewActionHandler,
)
from ost_visualizer.presentation.managers.detached_page_view_manager import (
    DetachedPageViewManager,
)
from ost_visualizer.presentation.services.annotation_write_coordinator import (
    AnnotationWriteCoordinator,
)
from ost_visualizer.presentation.visualization.native_page_plane import (
    NativePageImagePlaneProvider,
)
from ost_visualizer.presentation.visualization.pdf.services.page_render_prefetch_coordinator import (
    PageRenderPrefetchCoordinator,
)
from tests.paths import REPO_ROOT as _ROOT


def _production_python_sources() -> list[Path]:
    return list((_ROOT / "ost_visualizer").rglob("*.py"))


def _async_callback_report(tree, label):
    """Return (invalid callbacks, conditionally selected ``*_async_fn`` keywords).
    A ``*_async_fn`` argument must be chosen before invocation
    (``(lambda ...) if cond else None``); a lambda that decides at call time
    (``lambda ...: (lambda ...) if cond else None``) is invalid.
    """
    invalid = []
    selected = 0
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        for keyword in call.keywords:
            if not keyword.arg or not keyword.arg.endswith("_async_fn"):
                continue
            callbacks = [keyword.value]
            if isinstance(keyword.value, ast.IfExp):
                selected += 1
                callbacks = [keyword.value.body, keyword.value.orelse]
            for callback in callbacks:
                if not isinstance(callback, ast.Lambda) or not isinstance(
                    callback.body, ast.IfExp
                ):
                    continue
                returns_none = (
                    isinstance(callback.body.orelse, ast.Constant)
                    and callback.body.orelse.value is None
                )
                returns_callback = isinstance(
                    callback.body.body, ast.Lambda
                ) or isinstance(callback.body.orelse, ast.Lambda)
                if returns_none or returns_callback:
                    invalid.append(f"{label}:{callback.lineno}:{keyword.arg}")
    return invalid, selected


_FORBIDDEN_ATTRIBUTES = {
    "_last_mesh_args",
    "_last_mesh_options",
    "_clear_plan_view",
    "build_for_bounds",
    "on_page_selection",
    "push_async",
    "queue_mutation",
    "queue_takeoff_insert",
    "reconcile_local_commit",
    "update_named_view_name",
    "set_plan_texture_visibility",
}
_FORBIDDEN_DEFINITIONS = {
    "build_for_bounds",
    "push_async",
    "queue_mutation",
    "queue_takeoff_insert",
}
_FORBIDDEN_EVENT_NAMES = {
    "NamedViewCreatedEvent",
    "NamedViewRenamedEvent",
    "NamedViewDeletedEvent",
    "QueuedMutationWorkResult",
}


def _legacy_symbol_findings(tree):
    """Return (attributes, class/function names, definitions, create calls)."""
    attributes = set()
    names = set()
    definitions = set()
    create_calls = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr in _FORBIDDEN_ATTRIBUTES:
                attributes.add(node.attr)
            if (
                node.attr == "create"
                and isinstance(node.value, ast.Name)
                and node.value.id == "MeshSceneIdentity"
            ):
                create_calls += 1
        elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in _FORBIDDEN_EVENT_NAMES:
                names.add(node.name)
            if node.name in _FORBIDDEN_DEFINITIONS:
                definitions.add(node.name)
    return attributes, names, definitions, create_calls


def _attribute_names(tree):
    return {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}


def _subscribes_event_to_handler(tree, event_name, handler_name):
    """True when ``(<..>.event_name, <..>.handler_name)`` appear as adjacent items.
    Covers ``subscribe(AppEvents.X, self._h)`` calls and ``(AppEvents.X, self._h)``
    pairs in subscription tables, however the source is wrapped.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            items = node.args
        elif isinstance(node, (ast.Tuple, ast.List)):
            items = node.elts
        else:
            continue
        for first, second in itertools.pairwise(items):
            if (
                isinstance(first, ast.Attribute)
                and first.attr == event_name
                and isinstance(second, ast.Attribute)
                and second.attr == handler_name
            ):
                return True
    return False


def _calls_method_on_name(tree, owner_name, method_name):
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == method_name
        and isinstance(node.value, ast.Name)
        and node.value.id == owner_name
        for node in ast.walk(tree)
    )


def _defining_classes(owner, method, package_prefix):
    """Classes in ``owner``'s MRO from ``package_prefix`` that define ``method``.
    ``hasattr`` alone is satisfied by ``object`` (``__init__``) or by a Qt base
    class (``hideEvent``), so it cannot notice the project class losing the
    method.
    """
    return [
        klass
        for klass in owner.__mro__
        if klass.__module__.startswith(package_prefix) and method in vars(klass)
    ]


class CanonicalExecutionPathTests(unittest.TestCase):
    def test_optional_async_dialog_callbacks_are_selected_before_invocation(self):
        invalid_callbacks = []
        selected_keywords = 0
        presentation_root = _ROOT / "ost_visualizer" / "presentation"
        for path in presentation_root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            invalid, selected = _async_callback_report(
                tree, str(path.relative_to(_ROOT))
            )
            invalid_callbacks.extend(invalid)
            selected_keywords += selected
        self.assertEqual(invalid_callbacks, [])
        # Positive control: about eighteen dialog calls pass a conditionally
        # selected ``*_async_fn`` (counted with grep); the scan must see them.
        self.assertGreaterEqual(selected_keywords, 12)

    def test_registered_canonical_methods_exist(self):
        expected_methods = {
            MeshSceneIdentity: {"__init__", "__post_init__"},
            VisualizationService: {
                "refresh_mesh_view",
                "_start_mesh_generation_locked",
                "_mesh_worker_loop",
                "_on_scene_ready",
                "_claim_mesh_result",
                "_publish_empty_mesh_scene",
            },
            UIEventCoordinator: {
                "_update_page_selection",
                "_request_or_defer_mesh_refresh",
                "_on_native_scene_updated",
                "_replay_mesh_if_current",
                "_clear_mesh_views_for_scene_update",
                "handle_bid_selection",
                "_on_database_refreshed",
                "_on_takeoffs_changed",
                "_discard_mesh_camera_states",
                "_update_export_menu_state",
                "_sync_navigation_for_active_page",
            },
            NavigationStateMachine: {"compute_state_for"},
            OpenGLViewer: {
                "suspend_rendering",
                "hideEvent",
                "_save_current_camera",
                "_restore_saved_camera",
                "_initialize_camera_for_current_scene",
                "_connect_surface_notifications",
                "apply_scene_failure",
                "clear_scene",
                "cleanup",
            },
            ViewerSyncCoordinator: {"clear_plan_view"},
            NativePageImagePlaneProvider: {"build_for_scene"},
            PageRenderPrefetchCoordinator: {"cancel_pending"},
            PlanViewActionHandler: {
                "_publish_takeoffs_changed_for_pages",
                "on_positions_flushed",
            },
            AnnotationWriteCoordinator: {"publish_annotations_changed_for_pages"},
            DetachedPageViewManager: {
                "_on_takeoffs_changed",
                "_on_annotations_changed",
                "shutdown",
            },
        }
        for owner, methods in expected_methods.items():
            for method in methods:
                with self.subTest(owner=owner.__name__, method=method):
                    self.assertTrue(hasattr(owner, method))
                    self.assertTrue(
                        _defining_classes(owner, method, "ost_visualizer"),
                        f"{owner.__name__}.{method} is not defined by a project class",
                    )

    def test_forbidden_legacy_symbols_are_absent_from_production_ast(self):
        found_attributes: set[str] = set()
        found_names: set[str] = set()
        found_definitions: set[str] = set()
        mesh_identity_create_calls = 0
        scanned = 0
        for path in _production_python_sources():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            scanned += 1
            attributes, names, definitions, create_calls = _legacy_symbol_findings(tree)
            found_attributes |= attributes
            found_names |= names
            found_definitions |= definitions
            mesh_identity_create_calls += create_calls
        # Positive control: ~590 production modules exist (counted with find).
        self.assertGreaterEqual(scanned, 500)
        self.assertEqual(found_attributes, set())
        self.assertEqual(found_names, set())
        self.assertEqual(found_definitions, set())
        self.assertEqual(mesh_identity_create_calls, 0)

    def test_no_sql_schema_migration_utility_is_shipped(self):
        forbidden_names = {
            "_temporary_migrate_local_sql_collaboration.py",
            "migrate_sql_collaboration.py",
        }
        shipped = {
            path.name for path in (_ROOT / "tools").rglob("*.py") if path.is_file()
        }
        # Positive control: the tools tree is really being listed.
        self.assertIn("check_architecture.py", shipped)
        self.assertGreaterEqual(len(shipped), 5)
        self.assertTrue(forbidden_names.isdisjoint(shipped))

    def test_removed_event_and_refresh_routes_remain_absent(self):
        detached_source = (
            _ROOT
            / "ost_visualizer"
            / "presentation"
            / "managers"
            / "detached_page_view_manager.py"
        ).read_text(encoding="utf-8")
        builder_source = (
            _ROOT
            / "ost_visualizer"
            / "presentation"
            / "builders"
            / "component_builder.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("AppEvents.NATIVE_SCENE_UPDATED", detached_source)
        self.assertNotIn(
            "DATABASE_CAPABILITIES_CHANGED, self._on_database_refreshed",
            detached_source,
        )
        self.assertNotIn("canvas.set_plan_texture_provider", builder_source)
        # The same routes checked on the AST, which survives reformatting
        # (a line-wrapped subscription would defeat the substring checks).
        detached_tree = ast.parse(detached_source)
        builder_tree = ast.parse(builder_source)
        # Positive controls: the finders see real subscriptions and calls.
        self.assertTrue(
            _subscribes_event_to_handler(
                detached_tree, "DATABASE_REFRESHED", "_on_database_refreshed"
            )
        )
        self.assertIn("set_plan_texture_provider", _attribute_names(builder_tree))
        self.assertNotIn("NATIVE_SCENE_UPDATED", _attribute_names(detached_tree))
        self.assertFalse(
            _subscribes_event_to_handler(
                detached_tree,
                "DATABASE_CAPABILITIES_CHANGED",
                "_on_database_refreshed",
            )
        )
        self.assertFalse(
            _calls_method_on_name(builder_tree, "canvas", "set_plan_texture_provider")
        )

    def test_composite_menu_refresh_paths_do_not_refresh_toolbar_twice(self):
        coordinator_path = (
            _ROOT
            / "ost_visualizer"
            / "presentation"
            / "coordinators"
            / "ui_event_coordinator.py"
        )
        tree = ast.parse(
            coordinator_path.read_text(encoding="utf-8"),
            filename=str(coordinator_path),
        )
        target_methods = {
            "_on_tab_changed",
            "_finish_refresh",
            "update_layer_visibility_deferred",
            "update_all_layers_visibility_deferred",
        }
        methods = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name in target_methods
        }
        self.assertEqual(set(methods), target_methods)
        for method_name, method in methods.items():
            direct_toolbar_refreshes = [
                call
                for call in ast.walk(method)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "refresh"
                and isinstance(call.func.value, ast.Attribute)
                and call.func.value.attr == "_toolbar"
            ]
            with self.subTest(method=method_name):
                self.assertEqual(direct_toolbar_refreshes, [])


class CanonicalScannerSelfTests(unittest.TestCase):
    """Prove the source scanners flag violations on synthetic snippets."""

    def test_async_callback_scanner_flags_call_time_selection_only(self):
        invalid_forms = (
            "Dialog(save_async_fn=lambda c, d: None if x else None)",
            "Dialog(save_async_fn=lambda c, d: (lambda: 1) if x else None)",
            "Dialog(save_async_fn=lambda c, d: (lambda: 1) if x else (lambda: 2))",
            "Dialog(save_async_fn=(lambda c, d: g(c) if x else None) if y else None)",
        )
        for source in invalid_forms:
            with self.subTest(source=source):
                invalid, _selected = _async_callback_report(
                    ast.parse(source), "<snippet>"
                )
                self.assertEqual(len(invalid), 1)
                self.assertTrue(invalid[0].endswith(":save_async_fn"))

    def test_async_callback_scanner_accepts_pre_selected_callbacks(self):
        valid, selected = _async_callback_report(
            ast.parse(
                "Dialog(save_async_fn=((lambda c, d: g(c, d)) if x else None),"
                " other=lambda: None if y else 1,"
                " plain_async_fn=handler)"
            ),
            "<snippet>",
        )
        self.assertEqual(valid, [])
        self.assertEqual(selected, 1)

    def test_legacy_symbol_scanner_finds_attributes_definitions_and_creates(self):
        attributes, names, definitions, creates = _legacy_symbol_findings(
            ast.parse(
                "class NamedViewCreatedEvent: ...\n"
                "async def push_async(): ...\n"
                "def queue_mutation(): ...\n"
                "obj._last_mesh_args\n"
                "MeshSceneIdentity.create(1)\n"
            )
        )
        self.assertEqual(attributes, {"_last_mesh_args"})
        self.assertEqual(names, {"NamedViewCreatedEvent"})
        self.assertEqual(definitions, {"push_async", "queue_mutation"})
        self.assertEqual(creates, 1)
        self.assertEqual(
            _legacy_symbol_findings(ast.parse("def refresh_mesh_view(): ...\n")),
            (set(), set(), set(), 0),
        )

    def test_route_finders_see_wrapped_subscriptions_and_attribute_calls(self):
        wrapped = ast.parse(
            "table = [\n"
            "    (\n"
            "        AppEvents.DATABASE_CAPABILITIES_CHANGED,\n"
            "        self._on_database_refreshed,\n"
            "    ),\n"
            "]\n"
            "bus.subscribe(\n"
            "    AppEvents.DATABASE_CAPABILITIES_CHANGED, self._on_database_refreshed\n"
            ")\n"
        )
        self.assertTrue(
            _subscribes_event_to_handler(
                wrapped, "DATABASE_CAPABILITIES_CHANGED", "_on_database_refreshed"
            )
        )
        self.assertFalse(
            _subscribes_event_to_handler(
                wrapped, "DATABASE_REFRESHED", "_on_database_refreshed"
            )
        )
        self.assertTrue(
            _calls_method_on_name(
                ast.parse("canvas.set_plan_texture_provider(p)"),
                "canvas",
                "set_plan_texture_provider",
            )
        )
        self.assertFalse(
            _calls_method_on_name(
                ast.parse("handler.set_plan_texture_provider(p)"),
                "canvas",
                "set_plan_texture_provider",
            )
        )

    def test_defining_class_check_rejects_inherited_and_object_members(self):
        class Base:
            def shared(self):
                return 1

        class Derived(Base):
            def own(self):
                return 2

        prefix = __name__
        self.assertTrue(hasattr(Derived, "__init__"))
        self.assertEqual(_defining_classes(Derived, "__init__", prefix), [])
        self.assertEqual(_defining_classes(Derived, "shared", prefix), [Base])
        self.assertEqual(_defining_classes(Derived, "own", prefix), [Derived])
        self.assertEqual(_defining_classes(Derived, "missing", prefix), [])


if __name__ == "__main__":
    unittest.main()
