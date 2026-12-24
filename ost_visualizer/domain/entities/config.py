from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from ..errors import (
    must_be_a_boolean,
    must_be_finite,
    pdf_annotation_caption_ids_2,
    saved_setting_is_not_readable,
)
from .annotation_caption import DEFAULT_ANNOTATION_CAPTION_IDS
from .elevation_callout import ElevationCalloutSettings
from .font_definition import FontDefinition

if TYPE_CHECKING:
    from collections.abc import Callable


def _config_bool(data: dict, key: str) -> bool:
    value = data[key]
    if not isinstance(value, bool):
        raise must_be_a_boolean(key)
    return value


def _read_bool(_owner: type, data: dict, key: str) -> bool:
    return _config_bool(data, key)


def _read_str(_owner: type, data: dict, key: str) -> str:
    return str(data[key])


def _read_int(_owner: type, data: dict, key: str) -> int:
    try:
        return int(data[key])
    except OverflowError as exc:
        raise must_be_finite(key) from exc


def _read_value(_owner: type, data: dict, key: str) -> object:
    return data[key]


def _read_font(_owner: type, data: dict, key: str) -> FontDefinition:
    return FontDefinition.from_dict(data[key])


def _read_caption_ids(_owner: type, data: dict, key: str) -> tuple[str, ...]:
    caption_ids = data[key]
    if not isinstance(caption_ids, (list, tuple)):
        raise pdf_annotation_caption_ids_2()
    return tuple(str(value) for value in caption_ids)


def _is_saved_font(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return all(
        type(value.get(name)) is part_type
        for name, part_type in _SAVED_FONT_TYPES.items()
    )


def _require_saved_type(data: dict, key: str, read: Callable) -> None:
    value = data[key]
    if read is _read_font:
        if not _is_saved_font(value):
            raise saved_setting_is_not_readable(key)
    elif read in _TEXT_READERS and not isinstance(value, str):
        raise saved_setting_is_not_readable(key)


_TEXT_READERS = (_read_str, _read_value)
_SAVED_FONT_TYPES = {
    "family": str,
    "style_name": str,
    "point_size": int,
    "weight": int,
    "italic": bool,
    "underline": bool,
}
_CONFIG_FIELD_READERS = (
    ("display_modes_synced", _read_bool),
    ("display_mode_3d", _read_str),
    ("display_mode_2d", _read_str),
    ("grayscale_enabled", _read_bool),
    ("roping_selection_method", _read_str),
    ("display_page_index_with_sheet_name", _read_bool),
    ("display_sheet_number_with_sheet_name", _read_bool),
    ("hotlink_target", _read_str),
    ("show_toolbar_text", _read_bool),
    ("disable_high_resolution_images", _read_bool),
    ("enable_intelligent_paste", _read_bool),
    ("enable_advanced_mouse_controls", _read_bool),
    ("show_edges", _read_bool),
    ("show_tower_crane", _read_bool),
    ("default_auto_zoom_level", _read_int),
    ("use_full_window_crosshairs", _read_bool),
    ("crosshair_color", _read_str),
    ("crosshair_line_thickness", _read_int),
    ("allow_add_page_from_takeoff_tab", _read_bool),
    ("mouse_unpressed_snap_angle", _read_int),
    ("mouse_pressed_snap_angle", _read_int),
    ("snap_to_grid_enabled", _read_bool),
    ("snap_to_grid_threshold_px", _read_int),
    ("snap_to_pdf_lines_enabled", _read_bool),
    ("snap_to_pdf_lines_threshold_px", _read_int),
    ("snap_to_takeoffs_enabled", _read_bool),
    ("snap_to_takeoffs_threshold_px", _read_int),
    ("snap_to_right_angle_enabled", _read_bool),
    ("snap_to_right_angle_threshold_px", _read_int),
    ("pdf_annotation_captions_enabled", _read_bool),
    ("pdf_annotation_caption_ids", _read_caption_ids),
    ("html_elevation_callouts_enabled", _read_bool),
    ("pdf_elevation_callouts_enabled", _read_bool),
    ("elevation_callout_include_condition", _read_bool),
    ("elevation_callout_include_top", _read_bool),
    ("elevation_callout_include_bottom", _read_bool),
    ("elevation_callout_include_cubic_yards", _read_bool),
    ("html_elevation_callout_color", _read_str),
    ("pdf_elevation_callout_color", _read_str),
    ("ost_osp_export_drop_condition_elevation", _read_bool),
    ("csv_export_drop_condition_elevation", _read_bool),
    ("ai_takeoff_enabled", _read_bool),
    ("default_text_font", _read_font),
    ("default_area_label_font", _read_font),
    ("default_dimension_annotation_font", _read_font),
    ("default_style_label_font", _read_font),
    ("default_text_color", _read_value),
    ("default_area_label_color", _read_value),
    ("default_dimension_annotation_color", _read_value),
    ("default_style_label_color", _read_value),
    ("default_highlight_color", _read_value),
    ("default_hotlink_color", _read_value),
    ("inactive_object_color", _read_value),
    ("theme", _read_str),
    ("pdf_page_naming", _read_str),
    ("plan_texture_quality", _read_str),
)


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
    PLAN_TEXTURE_QUALITY_LOW: ClassVar[str] = "low"
    PLAN_TEXTURE_QUALITY_BALANCED: ClassVar[str] = "balanced"
    PLAN_TEXTURE_QUALITY_HIGH: ClassVar[str] = "high"
    DEFAULT_PLAN_TEXTURE_QUALITY: ClassVar[str] = PLAN_TEXTURE_QUALITY_BALANCED

    THEME_SYSTEM: ClassVar[str] = "system"
    THEME_DARK: ClassVar[str] = "dark"
    THEME_LIGHT: ClassVar[str] = "light"
    THEME_ATOM_ONE: ClassVar[str] = "atom_one"
    THEME_BLENDER: ClassVar[str] = "blender"
    THEME_CATPPUCCIN_FRAPPE: ClassVar[str] = "catppuccin_frappe"
    THEME_CATPPUCCIN_LATTE: ClassVar[str] = "catppuccin_latte"
    THEME_CATPPUCCIN_MACCHIATO: ClassVar[str] = "catppuccin_macchiato"
    THEME_CATPPUCCIN_MOCHA: ClassVar[str] = "catppuccin_mocha"
    THEME_DRACULA: ClassVar[str] = "dracula"
    THEME_GITHUB_DARK: ClassVar[str] = "github_dark"
    THEME_GITHUB_LIGHT: ClassVar[str] = "github_light"
    THEME_MODERN_DARK: ClassVar[str] = "modern_dark"
    THEME_MODERN_LIGHT: ClassVar[str] = "modern_light"
    THEME_MONOKAI: ClassVar[str] = "monokai"
    THEME_NORD: ClassVar[str] = "nord"
    THEME_ONE_DARK_TWO: ClassVar[str] = "one_dark_two"
    PALETTE_THEMES: ClassVar[tuple[str, ...]] = (
        THEME_ATOM_ONE,
        THEME_BLENDER,
        THEME_CATPPUCCIN_FRAPPE,
        THEME_CATPPUCCIN_LATTE,
        THEME_CATPPUCCIN_MACCHIATO,
        THEME_CATPPUCCIN_MOCHA,
        THEME_DRACULA,
        THEME_GITHUB_DARK,
        THEME_GITHUB_LIGHT,
        THEME_MODERN_DARK,
        THEME_MODERN_LIGHT,
        THEME_MONOKAI,
        THEME_NORD,
        THEME_ONE_DARK_TWO,
    )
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
    plan_texture_quality: str = DEFAULT_PLAN_TEXTURE_QUALITY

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
            "plan_texture_quality": self.plan_texture_quality,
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
        if not data:
            return cls()
        values = {
            key: read(cls, data, key)
            for key, read in _CONFIG_FIELD_READERS
            if key in data
        }
        return cls(**values)

    @classmethod
    def from_saved(cls, data: dict) -> tuple[Config, tuple[str, ...]]:
        values = {}
        unreadable = []
        for key, read in _CONFIG_FIELD_READERS:
            if key not in data:
                continue
            try:
                _require_saved_type(data, key, read)
                values[key] = read(cls, data, key)
            except (TypeError, ValueError):
                unreadable.append(key)
        return cls(**values), tuple(unreadable)
