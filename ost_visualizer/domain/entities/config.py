from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .annotation_caption import DEFAULT_ANNOTATION_CAPTION_IDS
from .elevation_callout import ElevationCalloutSettings
from .font_definition import FontDefinition


def _config_bool(data: dict, key: str) -> bool:
    value = data[key]
    if not isinstance(value, bool):
        raise TypeError(f"{key} must be a boolean")
    return value


@dataclass
class Config:
    DISPLAY_MODE_SOLID: ClassVar[str] = "Solid"
    DISPLAY_MODE_ORIGINAL: ClassVar[str] = "Original"
    DISPLAY_MODE_TRANSPARENT: ClassVar[str] = "Transparent"
    ROPING_SELECTION_TOUCHING: ClassVar[str] = "touching"
    ROPING_SELECTION_INCLUSIVE: ClassVar[str] = "inclusive"
    HOTLINK_TARGET_ANNOTATION: ClassVar[str] = "annotation"
    HOTLINK_TARGET_VIEW: ClassVar[str] = "view"
    HOTLINK_TARGET_MAIN: ClassVar[str] = "main"
    PDF_PAGE_NAMING_EXTRACTED: ClassVar[str] = "extracted"
    PDF_PAGE_NAMING_FILE_NAME: ClassVar[str] = "file_name"
    DEFAULT_PDF_PAGE_NAMING: ClassVar[str] = PDF_PAGE_NAMING_EXTRACTED
    THEME_SYSTEM: ClassVar[str] = "system"
    THEME_DARK: ClassVar[str] = "dark"
    THEME_LIGHT: ClassVar[str] = "light"
    DEFAULT_THEME: ClassVar[str] = THEME_SYSTEM
    DEFAULT_DISPLAY_MODE: ClassVar[str] = DISPLAY_MODE_ORIGINAL
    DEFAULT_ROPING_SELECTION_METHOD: ClassVar[str] = ROPING_SELECTION_TOUCHING
    DEFAULT_HOTLINK_TARGET: ClassVar[str] = HOTLINK_TARGET_ANNOTATION
    DEFAULT_AUTO_ZOOM_LEVEL: ClassVar[int] = 0
    DEFAULT_CROSSHAIR_COLOR: ClassVar[str] = "#00ff00"
    DEFAULT_CROSSHAIR_LINE_THICKNESS: ClassVar[int] = 1
    DEFAULT_MOUSE_UNPRESSED_SNAP_ANGLE: ClassVar[int] = 15
    DEFAULT_MOUSE_PRESSED_SNAP_ANGLE: ClassVar[int] = 0
    DEFAULT_SNAP_THRESHOLD_PX: ClassVar[int] = 8
    DEFAULT_ELEVATION_CALLOUT_COLOR: ClassVar[str] = "#ff0000"
    DEFAULT_TEXT_FONT: ClassVar[FontDefinition] = FontDefinition(
        "Arial", "Bold", 12, 700, False, False
    )
    DEFAULT_AREA_LABEL_FONT: ClassVar[FontDefinition] = FontDefinition(
        "Arial", "Bold", 10, 700, False, False
    )
    DEFAULT_DIMENSION_ANNOTATION_FONT: ClassVar[FontDefinition] = FontDefinition(
        "Arial", "Bold", 12, 700, False, False
    )
    DEFAULT_STYLE_LABEL_FONT: ClassVar[FontDefinition] = FontDefinition(
        "Arial", "Bold", 12, 700, False, False
    )
    DEFAULT_TEXT_COLOR: ClassVar[str] = "#ff0000"
    DEFAULT_AREA_LABEL_COLOR: ClassVar[str] = "#0000ff"
    DEFAULT_DIMENSION_ANNOTATION_COLOR: ClassVar[str] = "#000080"
    DEFAULT_STYLE_LABEL_COLOR: ClassVar[str] = "#000080"
    DEFAULT_HIGHLIGHT_COLOR: ClassVar[str] = "#ffff00"
    DEFAULT_HOTLINK_COLOR: ClassVar[str] = "#ff0000"
    DEFAULT_INACTIVE_OBJECT_COLOR: ClassVar[str] = "#d0d0d0"
    display_modes_synced: bool = True
    display_mode_3d: str = DEFAULT_DISPLAY_MODE
    display_mode_2d: str = DEFAULT_DISPLAY_MODE
    grayscale_enabled: bool = False
    show_edges: bool = False
    show_tower_crane: bool = True
    roping_selection_method: str = DEFAULT_ROPING_SELECTION_METHOD
    display_page_index_with_sheet_name: bool = False
    display_sheet_number_with_sheet_name: bool = False
    hotlink_target: str = DEFAULT_HOTLINK_TARGET
    show_toolbar_text: bool = True
    hidden_takeoff_toolbar_items: tuple[str, ...] = ()
    disable_high_resolution_images: bool = False
    enable_intelligent_paste: bool = True
    enable_advanced_mouse_controls: bool = True
    default_auto_zoom_level: int = DEFAULT_AUTO_ZOOM_LEVEL
    use_full_window_crosshairs: bool = False
    crosshair_color: str = DEFAULT_CROSSHAIR_COLOR
    crosshair_line_thickness: int = DEFAULT_CROSSHAIR_LINE_THICKNESS
    allow_add_page_from_takeoff_tab: bool = False
    mouse_unpressed_snap_angle: int = DEFAULT_MOUSE_UNPRESSED_SNAP_ANGLE
    mouse_pressed_snap_angle: int = DEFAULT_MOUSE_PRESSED_SNAP_ANGLE
    snap_to_grid_enabled: bool = True
    snap_to_grid_threshold_px: int = DEFAULT_SNAP_THRESHOLD_PX
    snap_to_pdf_lines_enabled: bool = True
    snap_to_pdf_lines_threshold_px: int = DEFAULT_SNAP_THRESHOLD_PX
    snap_to_takeoffs_enabled: bool = True
    snap_to_takeoffs_threshold_px: int = DEFAULT_SNAP_THRESHOLD_PX
    snap_to_right_angle_enabled: bool = True
    snap_to_right_angle_threshold_px: int = DEFAULT_SNAP_THRESHOLD_PX
    pdf_annotation_captions_enabled: bool = False
    pdf_annotation_caption_ids: tuple[str, ...] = DEFAULT_ANNOTATION_CAPTION_IDS
    html_elevation_callouts_enabled: bool = True
    pdf_elevation_callouts_enabled: bool = False
    elevation_callout_include_condition: bool = True
    elevation_callout_include_top: bool = True
    elevation_callout_include_bottom: bool = True
    elevation_callout_include_cubic_yards: bool = True
    html_elevation_callout_color: str = DEFAULT_ELEVATION_CALLOUT_COLOR
    pdf_elevation_callout_color: str = DEFAULT_ELEVATION_CALLOUT_COLOR
    ost_osp_export_drop_condition_elevation: bool = False
    csv_export_drop_condition_elevation: bool = False
    ai_takeoff_enabled: bool = False
    default_text_font: FontDefinition = DEFAULT_TEXT_FONT
    default_area_label_font: FontDefinition = DEFAULT_AREA_LABEL_FONT
    default_dimension_annotation_font: FontDefinition = (
        DEFAULT_DIMENSION_ANNOTATION_FONT
    )
    default_style_label_font: FontDefinition = DEFAULT_STYLE_LABEL_FONT
    default_text_color: str = DEFAULT_TEXT_COLOR
    default_area_label_color: str = DEFAULT_AREA_LABEL_COLOR
    default_dimension_annotation_color: str = DEFAULT_DIMENSION_ANNOTATION_COLOR
    default_style_label_color: str = DEFAULT_STYLE_LABEL_COLOR
    default_highlight_color: str = DEFAULT_HIGHLIGHT_COLOR
    default_hotlink_color: str = DEFAULT_HOTLINK_COLOR
    inactive_object_color: str = DEFAULT_INACTIVE_OBJECT_COLOR
    theme: str = DEFAULT_THEME
    pdf_page_naming: str = DEFAULT_PDF_PAGE_NAMING

    @staticmethod
    def normalize_hidden_toolbar_items(values) -> tuple[str, ...]:
        if not isinstance(values, (list, tuple)) or any(
            not isinstance(value, str) for value in values
        ):
            raise TypeError("hidden_takeoff_toolbar_items must be a list of strings")
        return tuple(sorted({value.strip() for value in values if value.strip()}))

    def to_dict(self) -> dict:
        return {
            "display_modes_synced": self.display_modes_synced,
            "display_mode_3d": self.display_mode_3d,
            "display_mode_2d": self.display_mode_2d,
            "grayscale_enabled": self.grayscale_enabled,
            "roping_selection_method": self.roping_selection_method,
            "display_page_index_with_sheet_name": (
                self.display_page_index_with_sheet_name
            ),
            "display_sheet_number_with_sheet_name": (
                self.display_sheet_number_with_sheet_name
            ),
            "hotlink_target": self.hotlink_target,
            "show_toolbar_text": self.show_toolbar_text,
            "hidden_takeoff_toolbar_items": list(self.hidden_takeoff_toolbar_items),
            "disable_high_resolution_images": self.disable_high_resolution_images,
            "enable_intelligent_paste": self.enable_intelligent_paste,
            "enable_advanced_mouse_controls": self.enable_advanced_mouse_controls,
            "show_edges": self.show_edges,
            "show_tower_crane": self.show_tower_crane,
            "default_auto_zoom_level": self.default_auto_zoom_level,
            "use_full_window_crosshairs": self.use_full_window_crosshairs,
            "crosshair_color": self.crosshair_color,
            "crosshair_line_thickness": self.crosshair_line_thickness,
            "allow_add_page_from_takeoff_tab": self.allow_add_page_from_takeoff_tab,
            "mouse_unpressed_snap_angle": self.mouse_unpressed_snap_angle,
            "mouse_pressed_snap_angle": self.mouse_pressed_snap_angle,
            "snap_to_grid_enabled": self.snap_to_grid_enabled,
            "snap_to_grid_threshold_px": self.snap_to_grid_threshold_px,
            "snap_to_pdf_lines_enabled": self.snap_to_pdf_lines_enabled,
            "snap_to_pdf_lines_threshold_px": self.snap_to_pdf_lines_threshold_px,
            "snap_to_takeoffs_enabled": self.snap_to_takeoffs_enabled,
            "snap_to_takeoffs_threshold_px": self.snap_to_takeoffs_threshold_px,
            "snap_to_right_angle_enabled": self.snap_to_right_angle_enabled,
            "snap_to_right_angle_threshold_px": self.snap_to_right_angle_threshold_px,
            "pdf_annotation_captions_enabled": self.pdf_annotation_captions_enabled,
            "pdf_annotation_caption_ids": list(self.pdf_annotation_caption_ids),
            "html_elevation_callouts_enabled": self.html_elevation_callouts_enabled,
            "pdf_elevation_callouts_enabled": self.pdf_elevation_callouts_enabled,
            "elevation_callout_include_condition": (
                self.elevation_callout_include_condition
            ),
            "elevation_callout_include_top": self.elevation_callout_include_top,
            "elevation_callout_include_bottom": self.elevation_callout_include_bottom,
            "elevation_callout_include_cubic_yards": (
                self.elevation_callout_include_cubic_yards
            ),
            "html_elevation_callout_color": self.html_elevation_callout_color,
            "pdf_elevation_callout_color": self.pdf_elevation_callout_color,
            "ost_osp_export_drop_condition_elevation": (
                self.ost_osp_export_drop_condition_elevation
            ),
            "csv_export_drop_condition_elevation": (
                self.csv_export_drop_condition_elevation
            ),
            "ai_takeoff_enabled": self.ai_takeoff_enabled,
            "default_text_font": self.default_text_font.to_dict(),
            "default_area_label_font": self.default_area_label_font.to_dict(),
            "default_dimension_annotation_font": (
                self.default_dimension_annotation_font.to_dict()
            ),
            "default_style_label_font": self.default_style_label_font.to_dict(),
            "default_text_color": self.default_text_color,
            "default_area_label_color": self.default_area_label_color,
            "default_dimension_annotation_color": (
                self.default_dimension_annotation_color
            ),
            "default_style_label_color": self.default_style_label_color,
            "default_highlight_color": self.default_highlight_color,
            "default_hotlink_color": self.default_hotlink_color,
            "inactive_object_color": self.inactive_object_color,
            "theme": self.theme,
            "pdf_page_naming": self.pdf_page_naming,
        }

    def elevation_callout_settings(self) -> ElevationCalloutSettings:
        return ElevationCalloutSettings(
            include_condition=self.elevation_callout_include_condition,
            include_top=self.elevation_callout_include_top,
            include_bottom=self.elevation_callout_include_bottom,
            include_cubic_yards=self.elevation_callout_include_cubic_yards,
        )

    @classmethod
    def from_dict(cls, data: dict) -> Config:
        config = cls()
        if not data:
            return config
        if "display_modes_synced" in data:
            config.display_modes_synced = _config_bool(data, "display_modes_synced")
        if "display_mode_3d" in data:
            config.display_mode_3d = str(data["display_mode_3d"])
        if "display_mode_2d" in data:
            config.display_mode_2d = str(data["display_mode_2d"])
        if "grayscale_enabled" in data:
            config.grayscale_enabled = _config_bool(data, "grayscale_enabled")
        if "roping_selection_method" in data:
            config.roping_selection_method = str(data["roping_selection_method"])
        if "display_page_index_with_sheet_name" in data:
            config.display_page_index_with_sheet_name = _config_bool(
                data, "display_page_index_with_sheet_name"
            )
        if "display_sheet_number_with_sheet_name" in data:
            config.display_sheet_number_with_sheet_name = _config_bool(
                data, "display_sheet_number_with_sheet_name"
            )
        if "hotlink_target" in data:
            config.hotlink_target = str(data["hotlink_target"])
        if "show_toolbar_text" in data:
            config.show_toolbar_text = _config_bool(data, "show_toolbar_text")
        if "hidden_takeoff_toolbar_items" in data:
            config.hidden_takeoff_toolbar_items = cls.normalize_hidden_toolbar_items(
                data["hidden_takeoff_toolbar_items"]
            )
        if "disable_high_resolution_images" in data:
            config.disable_high_resolution_images = _config_bool(
                data, "disable_high_resolution_images"
            )
        if "enable_intelligent_paste" in data:
            config.enable_intelligent_paste = _config_bool(
                data, "enable_intelligent_paste"
            )
        if "enable_advanced_mouse_controls" in data:
            config.enable_advanced_mouse_controls = _config_bool(
                data, "enable_advanced_mouse_controls"
            )
        if "show_edges" in data:
            config.show_edges = _config_bool(data, "show_edges")
        if "show_tower_crane" in data:
            config.show_tower_crane = _config_bool(data, "show_tower_crane")
        if "default_auto_zoom_level" in data:
            config.default_auto_zoom_level = int(data["default_auto_zoom_level"])
        if "use_full_window_crosshairs" in data:
            config.use_full_window_crosshairs = _config_bool(
                data, "use_full_window_crosshairs"
            )
        if "crosshair_color" in data:
            config.crosshair_color = str(data["crosshair_color"])
        if "crosshair_line_thickness" in data:
            config.crosshair_line_thickness = int(data["crosshair_line_thickness"])
        if "allow_add_page_from_takeoff_tab" in data:
            config.allow_add_page_from_takeoff_tab = _config_bool(
                data, "allow_add_page_from_takeoff_tab"
            )
        if "mouse_unpressed_snap_angle" in data:
            config.mouse_unpressed_snap_angle = int(data["mouse_unpressed_snap_angle"])
        if "mouse_pressed_snap_angle" in data:
            config.mouse_pressed_snap_angle = int(data["mouse_pressed_snap_angle"])
        if "snap_to_grid_enabled" in data:
            config.snap_to_grid_enabled = _config_bool(data, "snap_to_grid_enabled")
        if "snap_to_grid_threshold_px" in data:
            config.snap_to_grid_threshold_px = int(data["snap_to_grid_threshold_px"])
        if "snap_to_pdf_lines_enabled" in data:
            config.snap_to_pdf_lines_enabled = _config_bool(
                data, "snap_to_pdf_lines_enabled"
            )
        if "snap_to_pdf_lines_threshold_px" in data:
            config.snap_to_pdf_lines_threshold_px = int(
                data["snap_to_pdf_lines_threshold_px"]
            )
        if "snap_to_takeoffs_enabled" in data:
            config.snap_to_takeoffs_enabled = _config_bool(
                data, "snap_to_takeoffs_enabled"
            )
        if "snap_to_takeoffs_threshold_px" in data:
            config.snap_to_takeoffs_threshold_px = int(
                data["snap_to_takeoffs_threshold_px"]
            )
        if "snap_to_right_angle_enabled" in data:
            config.snap_to_right_angle_enabled = _config_bool(
                data, "snap_to_right_angle_enabled"
            )
        if "snap_to_right_angle_threshold_px" in data:
            config.snap_to_right_angle_threshold_px = int(
                data["snap_to_right_angle_threshold_px"]
            )
        if "pdf_annotation_captions_enabled" in data:
            config.pdf_annotation_captions_enabled = _config_bool(
                data, "pdf_annotation_captions_enabled"
            )
        if "pdf_annotation_caption_ids" in data:
            caption_ids = data["pdf_annotation_caption_ids"]
            if not isinstance(caption_ids, (list, tuple)):
                raise TypeError("pdf_annotation_caption_ids must be a list")
            config.pdf_annotation_caption_ids = tuple(
                str(value) for value in caption_ids
            )
        if "html_elevation_callouts_enabled" in data:
            config.html_elevation_callouts_enabled = _config_bool(
                data, "html_elevation_callouts_enabled"
            )
        if "pdf_elevation_callouts_enabled" in data:
            config.pdf_elevation_callouts_enabled = _config_bool(
                data, "pdf_elevation_callouts_enabled"
            )
        if "elevation_callout_include_condition" in data:
            config.elevation_callout_include_condition = _config_bool(
                data, "elevation_callout_include_condition"
            )
        if "elevation_callout_include_top" in data:
            config.elevation_callout_include_top = _config_bool(
                data, "elevation_callout_include_top"
            )
        if "elevation_callout_include_bottom" in data:
            config.elevation_callout_include_bottom = _config_bool(
                data, "elevation_callout_include_bottom"
            )
        if "elevation_callout_include_cubic_yards" in data:
            config.elevation_callout_include_cubic_yards = _config_bool(
                data, "elevation_callout_include_cubic_yards"
            )
        if "html_elevation_callout_color" in data:
            config.html_elevation_callout_color = str(
                data["html_elevation_callout_color"]
            )
        if "pdf_elevation_callout_color" in data:
            config.pdf_elevation_callout_color = str(
                data["pdf_elevation_callout_color"]
            )
        if "ost_osp_export_drop_condition_elevation" in data:
            config.ost_osp_export_drop_condition_elevation = _config_bool(
                data, "ost_osp_export_drop_condition_elevation"
            )
        if "csv_export_drop_condition_elevation" in data:
            config.csv_export_drop_condition_elevation = _config_bool(
                data, "csv_export_drop_condition_elevation"
            )
        if "ai_takeoff_enabled" in data:
            config.ai_takeoff_enabled = _config_bool(data, "ai_takeoff_enabled")
        if "default_text_font" in data:
            config.default_text_font = FontDefinition.from_dict(
                data["default_text_font"]
            )
        if "default_area_label_font" in data:
            config.default_area_label_font = FontDefinition.from_dict(
                data["default_area_label_font"]
            )
        if "default_dimension_annotation_font" in data:
            config.default_dimension_annotation_font = FontDefinition.from_dict(
                data["default_dimension_annotation_font"]
            )
        if "default_style_label_font" in data:
            config.default_style_label_font = FontDefinition.from_dict(
                data["default_style_label_font"]
            )
        if "default_text_color" in data:
            config.default_text_color = data["default_text_color"]
        if "default_area_label_color" in data:
            config.default_area_label_color = data["default_area_label_color"]
        if "default_dimension_annotation_color" in data:
            config.default_dimension_annotation_color = data[
                "default_dimension_annotation_color"
            ]
        if "default_style_label_color" in data:
            config.default_style_label_color = data["default_style_label_color"]
        if "default_highlight_color" in data:
            config.default_highlight_color = data["default_highlight_color"]
        if "default_hotlink_color" in data:
            config.default_hotlink_color = data["default_hotlink_color"]
        if "inactive_object_color" in data:
            config.inactive_object_color = data["inactive_object_color"]
        if "theme" in data:
            config.theme = str(data["theme"])
        if "pdf_page_naming" in data:
            config.pdf_page_naming = str(data["pdf_page_naming"])
        return config
