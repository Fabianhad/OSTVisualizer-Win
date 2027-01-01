import dataclasses
import math
import unittest
from types import SimpleNamespace
from unittest.mock import create_autospec, patch, sentinel

from ost_visualizer.application.dtos.mesh_geometry_dto import MeshGeometry
from ost_visualizer.application.interfaces.i_coordinate_transformer import (
    ICoordinateTransformer,
)
from ost_visualizer.application.interfaces.i_html_renderer import (
    HtmlRenderRequest,
    IHtmlRenderer,
)
from ost_visualizer.application.interfaces.i_mesh_generator import MeshData
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.elevation_callout import ElevationCalloutSettings
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.infrastructure import visualization_provider
from ost_visualizer.infrastructure.visualization_provider import (
    VisualizationProvider,
    _ExportStrategyAdapter,
    _HtmlExportStrategyAdapter,
    _HtmlRendererAdapter,
    _MeshGeneratorAdapter,
    _prepare_export_filename,
)
from ost_visualizer.presentation.visualization.renderers.threejs.threejs_renderer import (
    PageTakeoffStyle,
    _build_multi_page_data,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.presentation.visualization.renderers.threejs.export_support import (
    _TakeoffService as _export_support__TakeoffService,
)


class ExportFilenameTests(unittest.TestCase):
    def test_suggested_export_filename_replaces_windows_control_characters(self):
        self.assertEqual(
            _prepare_export_filename("pdf", "Bid\nOne", ["A1\tPlan"]),
            "Bid_One - A1_Plan.pdf",
        )
        self.assertEqual(
            _prepare_export_filename("pdf", "B\x00\x1fB", ["P\r\x01P"]),
            "B__B - P__P.pdf",
        )
        self.assertEqual(
            _prepare_export_filename("pdf", 'Bid\\"Q"', [" P\u00a0 "]),
            "Bid__Q_ -  P\u00a0 .pdf",
        )


class ExportFilenameCompatibilityTests(unittest.TestCase):
    def test_export_filename_consolidation_preserves_html_and_mesh_policy(self):
        html = _HtmlExportStrategyAdapter(object())
        obj = _ExportStrategyAdapter("OBJ", "obj", object, None, None, None)
        cases = (
            ("Bid", ["Page"], "Bid - Page"),
            ("Bid", ["One", "Two"], "Bid - One + Two"),
            ("Bid", ["One", "Two", "Three"], "Bid - One + Two + 1 more"),
            ("Bid", ["A/B:*?<>|"], "Bid - A_B______"),
            ("Bid", ['A\\B"C'], "Bid - A_B_C"),
            ("Bid", ["Tab\tNew\nLine\x1f"], "Bid - Tab_New_Line_"),
            ("Bid/Phase:*?<>|", ["Page"], "Bid_Phase______ - Page"),
            ("", ["Page"], "Bid - Page"),
            ("Bid", [""], "Bid - Page"),
            ("Bíd", ["Páge"], "Bíd - Páge"),
            ("Bid", ["Same", "Same"], "Bid - Same + Same"),
        )
        for bid_name, page_names, stem in cases:
            with self.subTest(bid_name=bid_name, page_names=page_names):
                self.assertEqual(
                    html.prepare_filename(bid_name, page_names), stem + ".html"
                )
                self.assertEqual(
                    obj.prepare_filename(bid_name, page_names), stem + ".obj"
                )
        self.assertEqual(html.get_dialog_title(1), "Export page as HTML")
        self.assertEqual(obj.get_dialog_title(3), "Export 3 pages as OBJ")

    def test_every_format_proposes_a_usable_name_for_an_unusable_bid_name(self):
        formats = (
            _HtmlExportStrategyAdapter(object()),
            *(
                _ExportStrategyAdapter(key.upper(), key, object, None, None, None)
                for key in ("obj", "dxf", "fbx")
            ),
        )
        cases = (
            ("", ["Page"], "Bid - Page"),
            (" \t", ["One", "Two"], "Bid - One + Two"),
            ("", ["One", "Two", "Three"], "Bid - One + Two + 1 more"),
            ("CON", ["Page"], "CON_ - Page"),
            ("com1.2", ["One", "Two"], "com1_.2 - One + Two"),
            ("", [""], "Bid - Page"),
            ("Lot", [" "], "Lot - Page"),
            ("Lot", ["One", ""], "Lot - One + Page"),
            ("Lot", ["", "Two", "Three"], "Lot - Page + Two + 1 more"),
            ("Lot", ["NUL"], "Lot - NUL"),
            (".5 Acre Site", ["Plan"], ".5 Acre Site - Plan"),
        )
        for strategy in formats:
            for bid_name, page_names, stem in cases:
                with self.subTest(
                    extension=strategy.extension, bid=bid_name, pages=page_names
                ):
                    self.assertEqual(
                        strategy.prepare_filename(bid_name, page_names),
                        f"{stem}.{strategy.extension}",
                    )

    def test_export_filename_consolidation_preserves_long_name_fallbacks(self):
        html = _HtmlExportStrategyAdapter(object())
        obj = _ExportStrategyAdapter("OBJ", "obj", object, None, None, None)
        long_bid = "B" * 300
        self.assertEqual(
            html.prepare_filename(long_bid, ["Page"]),
            "B" * 240 + "... - Page.html",
        )
        self.assertEqual(
            obj.prepare_filename(long_bid, ["Page"]),
            "B" * 241 + "... - Page.obj",
        )
        long_page = "P" * 300
        self.assertEqual(
            html.prepare_filename("Bid", [long_page]),
            "P" * 247 + "....html",
        )
        self.assertEqual(
            obj.prepare_filename("Bid", [long_page]),
            "P" * 248 + "....obj",
        )
        self.assertEqual(
            html.prepare_filename("Bid", [long_page, long_page]),
            "Export_2_pages.html",
        )
        self.assertEqual(
            obj.prepare_filename("Bid", [long_page, long_page, long_page]),
            "Export_3_pages.obj",
        )

    def test_export_filename_length_boundary_is_255_characters(self):
        html = _HtmlExportStrategyAdapter(object())
        suffix = " - Page.html"
        exact_bid = "B" * (255 - len(suffix))
        self.assertEqual(html.prepare_filename(exact_bid, ["Page"]), exact_bid + suffix)
        over_bid = "B" * (256 - len(suffix))
        truncated = html.prepare_filename(over_bid, ["Page"])
        self.assertEqual(len(truncated), 255)
        self.assertEqual(truncated, "B" * (len(over_bid) - 1 - 3) + "..." + suffix)
        short_bid = "B" * 10
        long_page = "P" * 300
        self.assertEqual(
            html.prepare_filename(short_bid, [long_page]),
            "P" * 247 + "....html",
        )

    def test_page_name_that_fits_beside_the_extension_is_kept_whole(self):
        self.assertEqual(
            _prepare_export_filename("obj", "Project", ["P" * 251]), "P" * 251 + ".obj"
        )
        self.assertEqual(
            _prepare_export_filename("obj", "Project", ["P" * 252]),
            "P" * 248 + "....obj",
        )

    def test_a_reserved_page_name_that_starts_the_file_name_gets_an_underscore(self):
        for page, expected in (
            ("CON." + "x" * 251, "CON_." + "x" * 243 + "....obj"),
            ("nul ." + "x" * 300, "nul_ ." + "x" * 242 + "....obj"),
        ):
            with self.subTest(page=page[:5]):
                filename = _prepare_export_filename("obj", "Project", [page])
                self.assertEqual(filename, expected)
                self.assertEqual(len(filename), 255)

    def test_only_the_project_name_is_shortened_when_the_page_name_repeats_it(self):
        self.assertEqual(
            _prepare_export_filename("obj", "B" * 200, ["B" * 200]),
            "B" * 45 + "... - " + "B" * 200 + ".obj",
        )


class ThreejsExportLayerTests(unittest.TestCase):
    _RENDERER = (
        "ost_visualizer.infrastructure.visualization_provider.visualize_with_threejs"
    )

    def _adapter(self):
        self.coordinate_system = object()
        self.color_service = ColorService()
        self.takeoff_service = _export_support__TakeoffService()
        return _HtmlRendererAdapter(
            SimpleNamespace(create=lambda: self.coordinate_system),
            self.color_service,
            self.takeoff_service,
        )

    def test_html_renderer_adapter_reports_missing_output_as_failure(self):
        adapter = self._adapter()
        conditions = {"condition-1": Condition(uid="condition-1", condition_type=1)}
        takeoffs = [Takeoff(uid="takeoff-1", condition_uid="condition-1")]
        with patch(self._RENDERER, return_value=None) as renderer:
            result = adapter.render(
                HtmlRenderRequest(
                    bid_conditions=conditions,
                    bid_takeoffs=takeoffs,
                    output_path="missing.html",
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                    include_elevation_callouts=False,
                )
            )
        self.assertIs(result, False)
        renderer.assert_called_once()
        self.assertEqual(
            renderer.call_args.args[:5],
            (
                conditions,
                takeoffs,
                self.coordinate_system,
                self.color_service,
                self.takeoff_service,
            ),
        )
        self.assertEqual(renderer.call_args.args[5].output_path, "missing.html")

    def test_html_renderer_adapter_reports_written_output_as_success(self):
        adapter = self._adapter()
        with patch(self._RENDERER, return_value="out.html") as renderer:
            result = adapter.render(
                HtmlRenderRequest(
                    bid_conditions={},
                    bid_takeoffs=[],
                    output_path="out.html",
                    title="Bid - Page",
                    display_mode_3d=Config.DISPLAY_MODE_TRANSPARENT,
                    display_mode_2d=Config.DISPLAY_MODE_ORIGINAL,
                    display_modes_synced=False,
                    grayscale_enabled=False,
                    inactive_object_color="#345678",
                    include_elevation_callouts=True,
                    elevation_callout_color="#123456",
                    subtitle="Bid notes",
                    show_edges=True,
                )
            )
        self.assertIs(result, True)
        kwargs = vars(renderer.call_args.args[5])
        self.assertEqual(kwargs["subtitle"], "Bid notes")
        self.assertIs(kwargs["show_edges"], True)
        self.assertEqual(kwargs["title"], "Bid - Page")
        self.assertEqual(kwargs["output_path"], "out.html")
        self.assertIs(kwargs["auto_open"], False)
        self.assertEqual(kwargs["display_mode_3d"], Config.DISPLAY_MODE_TRANSPARENT)
        self.assertEqual(kwargs["display_mode_2d"], Config.DISPLAY_MODE_ORIGINAL)
        self.assertIs(kwargs["display_modes_synced"], False)
        self.assertIs(kwargs["grayscale_enabled"], False)
        self.assertEqual(kwargs["inactive_object_color"], "#345678")
        self.assertIs(kwargs["include_elevation_callouts"], True)
        self.assertEqual(kwargs["elevation_callout_color"], "#123456")

    def test_page_assembly_forwards_the_2d_takeoff_style_to_the_processor(self):
        settings = ElevationCalloutSettings(include_top=False)
        takeoff = Takeoff(uid="t1", condition_uid="c1", page_uid="page-1")
        page = {
            "uid": "page-1",
            "label": "A1",
            "name": "A1",
            "sheet_no": "A1",
            "sequence": 1,
            "width": 72.0,
            "height": 72.0,
            "page_width": 1.0,
            "page_height": 1.0,
            "image_layer_uid": "image",
            "pdf_path": "",
            "pdf_page_index": 0,
            "scale_ratio": 2.0,
            "rotation": 90,
            "flip_x": True,
            "flip_y": False,
        }
        with patch(
            "ost_visualizer.presentation.visualization.renderers.threejs."
            "threejs_renderer.process_takeoffs_2d_for_threejs",
            return_value=(["takeoff-entry"], ["callout-entry"]),
        ) as process:
            _entries, _documents, takeoffs_2d, callouts = _build_multi_page_data(
                [page],
                {"c1": Condition(uid="c1", condition_type=1)},
                [takeoff],
                ColorService(),
                _export_support__TakeoffService(),
                Config.DISPLAY_MODE_ORIGINAL,
                False,
                {"page-1": "area-1"},
                page_floor_elevations={},
                style=PageTakeoffStyle(
                    inactive_object_color="#345678",
                    include_elevation_callouts=True,
                    elevation_callout_settings=settings,
                    elevation_callout_color="#123456",
                ),
            )
        self.assertEqual(
            (takeoffs_2d, callouts), (["takeoff-entry"], ["callout-entry"])
        )
        process.assert_called_once()
        self.assertEqual(process.call_args.args[1], [takeoff])
        self.assertEqual(process.call_args.args[4]["scale_factor2"], 2.0)
        self.assertEqual(
            process.call_args.kwargs,
            {
                "include_elevation_callouts": True,
                "display_mode": Config.DISPLAY_MODE_ORIGINAL,
                "grayscale_enabled": False,
                "inactive_object_color": "#345678",
                "page_area_selections": {"page-1": "area-1"},
                "elevation_callout_settings": settings,
                "elevation_callout_color": "#123456",
            },
        )

    def test_html_renderer_adapter_does_not_hide_rendering_errors(self):
        adapter = self._adapter()
        with (
            patch(
                self._RENDERER,
                side_effect=RuntimeError("render failed"),
            ) as renderer,
            self.assertRaisesRegex(RuntimeError, "render failed"),
        ):
            adapter.render(
                HtmlRenderRequest(
                    bid_conditions={},
                    bid_takeoffs=[],
                    output_path="missing.html",
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                    include_elevation_callouts=False,
                )
            )
        renderer.assert_called_once()

    def test_html_strategy_passes_saved_callout_options_to_renderer(self):
        renderer = create_autospec(IHtmlRenderer, instance=True)
        renderer.render.return_value = True
        strategy = _HtmlExportStrategyAdapter(renderer)
        config = Config(
            display_mode_3d=Config.DISPLAY_MODE_TRANSPARENT,
            display_mode_2d=Config.DISPLAY_MODE_SOLID,
            display_modes_synced=False,
            grayscale_enabled=True,
            html_elevation_callouts_enabled=False,
            elevation_callout_include_condition=False,
            elevation_callout_include_top=True,
            elevation_callout_include_bottom=False,
            elevation_callout_include_cubic_yards=False,
            html_elevation_callout_color="#123456",
            inactive_object_color="#345678",
        )
        conditions = {"condition-1": Condition(uid="condition-1", condition_type=1)}
        takeoffs = [Takeoff(uid="takeoff-1", condition_uid="condition-1")]
        options = strategy.get_export_options(config)
        result = strategy.execute_export(conditions, takeoffs, "out.html", **options)
        self.assertIs(result, True)
        renderer.render.assert_called_once()
        options = vars(renderer.render.call_args.args[0])
        self.assertEqual(
            (
                options["bid_conditions"],
                options["bid_takeoffs"],
                options["output_path"],
            ),
            (conditions, takeoffs, "out.html"),
        )
        self.assertIs(options["include_elevation_callouts"], False)
        self.assertEqual(
            options["elevation_callout_settings"],
            ElevationCalloutSettings(
                include_condition=False,
                include_top=True,
                include_bottom=False,
                include_cubic_yards=False,
            ),
        )
        self.assertEqual(options["elevation_callout_color"], "#123456")
        self.assertEqual(options["inactive_object_color"], "#345678")
        self.assertEqual(options["display_mode_3d"], Config.DISPLAY_MODE_TRANSPARENT)
        self.assertEqual(options["display_mode_2d"], Config.DISPLAY_MODE_SOLID)
        self.assertIs(options["display_modes_synced"], False)
        self.assertIs(options["grayscale_enabled"], True)
        self.assertIs(options["auto_open"], False)
        self.assertIs(options["show_edges"], False)
        self.assertEqual(options["subtitle"], "")

    def test_html_strategy_forwards_edges_preference_and_subtitle(self):
        renderer = create_autospec(IHtmlRenderer, instance=True)
        renderer.render.return_value = True
        strategy = _HtmlExportStrategyAdapter(renderer)
        conditions = {"condition-1": Condition(uid="condition-1", condition_type=1)}
        takeoffs = [Takeoff(uid="takeoff-1", condition_uid="condition-1")]
        options = strategy.get_export_options(Config(show_edges=True))
        self.assertIs(options["show_edges"], True)
        options["subtitle"] = "11-6-26 Bid"
        strategy.execute_export(conditions, takeoffs, "out.html", **options)
        kwargs = vars(renderer.render.call_args.args[0])
        self.assertIs(kwargs["show_edges"], True)
        self.assertEqual(kwargs["subtitle"], "11-6-26 Bid")

    def test_html_title_is_the_bid_name_without_page_names(self):
        strategy = _HtmlExportStrategyAdapter(
            create_autospec(IHtmlRenderer, instance=True)
        )
        self.assertEqual(
            strategy.prepare_title(
                " 26-063 41 Maryland Ave Apartments, MD ", ["A1", "A2", "A3"]
            ),
            "26-063 41 Maryland Ave Apartments, MD",
        )

    def test_html_strategy_exports_only_supported_condition_types(self):
        renderer = create_autospec(IHtmlRenderer, instance=True)
        renderer.render.return_value = True
        strategy = _HtmlExportStrategyAdapter(renderer)
        options = strategy.get_export_options(Config())
        conditions = {
            "linear": Condition(uid="linear", condition_type=Condition.TYPE_LINEAR),
            "area": Condition(uid="area", condition_type=Condition.TYPE_AREA),
            "count": Condition(uid="count", condition_type=Condition.TYPE_COUNT),
            "attachment": Condition(
                uid="attachment", condition_type=Condition.TYPE_ATTACHMENT
            ),
            "unsupported": Condition(uid="unsupported", condition_type=99),
        }
        takeoffs = [
            Takeoff(uid=f"takeoff-{uid}", condition_uid=uid)
            for uid in (*conditions, "missing-condition")
        ]
        self.assertTrue(
            strategy.execute_export(conditions, takeoffs, "out.html", **options)
        )
        exported = renderer.render.call_args.args[0].bid_takeoffs
        self.assertEqual(
            [takeoff.condition_uid for takeoff in exported],
            ["linear", "area", "count", "attachment"],
        )
        renderer.render.reset_mock()
        unsupported_only = [takeoffs[4], takeoffs[5]]
        self.assertIs(
            strategy.execute_export(
                conditions, unsupported_only, "out.html", **options
            ),
            False,
        )
        renderer.render.assert_not_called()

    def test_html_renderer_forwards_every_request_field_to_the_scene(self):
        fields = {
            field.name: getattr(sentinel, field.name)
            for field in dataclasses.fields(HtmlRenderRequest)
        }
        with patch(self._RENDERER, return_value="out.html") as renderer:
            self._adapter().render(HtmlRenderRequest(**fields))
        arguments = renderer.call_args.args
        self.assertEqual(
            arguments[:2], (fields.pop("bid_conditions"), fields.pop("bid_takeoffs"))
        )
        self.assertEqual(vars(arguments[5]), fields)

    def test_html_strategy_hands_all_options_to_the_renderer(self):
        renderer = create_autospec(IHtmlRenderer, instance=True)
        strategy = _HtmlExportStrategyAdapter(renderer)
        conditions = {"condition-1": Condition(uid="condition-1", condition_type=1)}
        takeoffs = [Takeoff(uid="takeoff-1", condition_uid="condition-1")]
        extra = {
            name: getattr(sentinel, name)
            for name in (
                "title",
                "pages",
                "active_page_uid",
                "layers",
                "areas",
                "page_image_layer",
                "subtitle",
                "on_page_without_drawing",
            )
        }
        options = strategy.get_export_options(
            Config(
                display_mode_3d="Transparent",
                display_mode_2d="Original",
                display_modes_synced=False,
                grayscale_enabled=False,
                inactive_object_color="#345678",
                html_elevation_callouts_enabled=True,
                html_elevation_callout_color="#123456",
                show_edges=True,
                show_tower_crane=False,
            ),
            {"page-1": "area-1"},
        )
        strategy.execute_export(conditions, takeoffs, "out.html", **options, **extra)
        self.assertEqual(
            vars(renderer.render.call_args.args[0]),
            {
                **extra,
                "bid_conditions": conditions,
                "bid_takeoffs": takeoffs,
                "output_path": "out.html",
                "auto_open": False,
                "display_mode_3d": "Transparent",
                "display_mode_2d": "Original",
                "display_modes_synced": False,
                "grayscale_enabled": False,
                "inactive_object_color": "#345678",
                "page_area_selections": {"page-1": "area-1"},
                "include_elevation_callouts": True,
                "elevation_callout_settings": ElevationCalloutSettings(),
                "elevation_callout_color": "#123456",
                "show_edges": True,
                "show_tower_crane": False,
            },
        )


class VisualizationProviderTests(unittest.TestCase):
    def test_mesh_formats_export_with_their_own_exporter_and_display_mode(self):
        config = Config(
            display_mode_3d="Transparent",
            display_mode_2d="Solid",
            grayscale_enabled=False,
            inactive_object_color="#345678",
        )
        for key, name, exporter_name, display_mode in (
            ("obj", "OBJ", "OBJExporter", "Transparent"),
            ("dxf", "DXF", "DXFExporter", "Solid"),
            ("fbx", "FBX", "FBXExporter", "Transparent"),
        ):
            with (
                self.subTest(format=key),
                patch.object(
                    visualization_provider, exporter_name, autospec=True
                ) as exporter,
            ):
                strategy = VisualizationProvider(
                    sentinel.takeoff_service
                ).get_export_strategy(key)
                self.assertEqual((strategy.name, strategy.extension), (name, key))
                options = strategy.get_export_options(config, {"page-1": "area-1"})
                self.assertEqual(
                    options,
                    {
                        "display_mode": display_mode,
                        "grayscale_enabled": False,
                        "inactive_object_color": "#345678",
                        "page_area_selections": {"page-1": "area-1"},
                    },
                )
                export = exporter.return_value.export
                export.return_value = sentinel.exported
                self.assertIs(
                    strategy.execute_export(
                        sentinel.conditions, sentinel.takeoffs, "out", **options
                    ),
                    sentinel.exported,
                )
                export.assert_called_once_with(
                    sentinel.conditions, sentinel.takeoffs, "out", **options
                )
                coordinates, colors, takeoff_service = exporter.call_args.args
                self.assertTrue(hasattr(coordinates, "transform_to_3d"))
                self.assertIsInstance(colors, ColorService)
                self.assertIs(takeoff_service, sentinel.takeoff_service)

    def test_formats_and_options_without_a_page_area_selection(self):
        provider = VisualizationProvider(sentinel.takeoff_service)
        self.assertEqual(
            provider.get_available_formats(), ["obj", "dxf", "fbx", "html"]
        )
        self.assertIsNone(provider.get_export_strategy("pdf"))
        html = provider.get_export_strategy("html")
        self.assertEqual((html.name, html.extension), ("HTML", "html"))
        for key in ("obj", "html"):
            with self.subTest(format=key):
                self.assertNotIn(
                    "page_area_selections",
                    provider.get_export_strategy(key).get_export_options(Config()),
                )

    def test_meshes_are_built_with_one_scaled_coordinate_system_for_each_page(self):
        created = []

        def create():
            created.append(create_autospec(ICoordinateTransformer, instance=True))
            return created[-1]

        generator = _MeshGeneratorAdapter(
            SimpleNamespace(create=create), sentinel.colors, sentinel.takeoff_service
        )
        page_infos = {
            1: {
                "scale_factor1": 2,
                "scale_factor2": 4,
                "width": 10,
                "height": 5,
                "rotation": 90,
            },
            2: {"width": 0.5, "height": 0.25},
            3: {"height": 5},
            4: {"width": 5},
            5: {"width": -0.5, "height": 5},
            6: {"width": 5, "height": -0.5},
            7: {"width": math.nan, "height": 5},
            8: {"width": 5, "height": math.inf},
            9: {"width": 3, "height": 4},
        }
        built = (sentinel.meshes, sentinel.mesh_colors, sentinel.bounds)
        with patch.object(
            visualization_provider, "process_takeoffs_to_meshes", return_value=built
        ) as process:
            self.assertEqual(
                generator.generate_meshes(
                    sentinel.conditions,
                    sentinel.takeoffs,
                    {"page-1": "area-1"},
                    "Transparent",
                    False,
                    inactive_object_color="#345678",
                    page_infos=page_infos,
                ),
                built,
            )
            generator.generate_meshes({}, [], inactive_object_color="#345678")
        first, second = process.call_args_list
        self.assertEqual(
            first.args, (sentinel.conditions, sentinel.takeoffs, created[0])
        )
        by_page = first.kwargs.pop("coordinate_systems_by_page")
        self.assertEqual(
            first.kwargs,
            {
                "color_service": sentinel.colors,
                "takeoff_service": sentinel.takeoff_service,
                "page_area_selections": {"page-1": "area-1"},
                "display_mode": "Transparent",
                "grayscale_enabled": False,
                "inactive_object_color": "#345678",
            },
        )
        unscaled = {"scale_factor1": 1.0, "scale_factor2": 1.0}
        self.assertEqual(
            {
                page_uid: system.update_page_info.call_args.args[0]
                for page_uid, system in by_page.items()
            },
            {
                "1": {**unscaled, "width": 20.0, "height": 10.0, "rotation": 90},
                "2": {**unscaled, "width": 0.5, "height": 0.25},
                "9": {**unscaled, "width": 3.0, "height": 4.0},
            },
        )
        self.assertEqual(
            (
                second.kwargs["coordinate_systems_by_page"],
                second.kwargs["display_mode"],
                second.kwargs["grayscale_enabled"],
            ),
            ({}, "Solid", True),
        )

    def test_meshes_become_geometries_with_the_colors_of_their_takeoffs(self):
        triangle = MeshData([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
        geometries = VisualizationProvider(
            sentinel.takeoff_service
        ).convert_meshes_to_geometries(
            [triangle],
            {
                "mesh_0": {
                    "color": "#345678",
                    "opacity": 0.5,
                    "page_uid": "page-1",
                    "condition_uid": "condition-1",
                    "takeoff_uid": "takeoff-1",
                }
            },
        )
        self.assertEqual(
            geometries,
            [
                MeshGeometry(
                    vertices=[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0],
                    normals=[0.0, 0.0, 1.0] * 3,
                    indices=[0, 1, 2],
                    color="#345678",
                    opacity=0.5,
                    page_uid="page-1",
                    condition_uid="condition-1",
                    takeoff_uid="takeoff-1",
                )
            ],
        )
