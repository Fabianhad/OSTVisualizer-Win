import logging
from collections.abc import Set
from dataclasses import replace

from ...shared.texts import (
    CONFIG_AGGREGATE_LOG_INVALID_IN_CONFIG_USING_CANONICAL_DEFAULT,
    CONFIG_AGGREGATE_LOG_INVALID_IN_CONFIG_USING_DEFAULT,
    CONFIG_AGGREGATE_LOG_INVALID_OR_DUPLICATE_PDF_ANNOTATION_CAPTION,
    CONFIG_AGGREGATE_LOG_SETTINGS_ARE_KEPT_IN_MEMORY_ONLY,
)
from ..entities.annotation_caption import SUPPORTED_ANNOTATION_CAPTION_IDS
from ..entities.config import Config
from ..entities.font_definition import FontDefinition
from ..repositories.i_config_repository import (
    DamagedSettingsNotCopiedError,
    IConfigRepository,
)

_MAX_FONT_POINT_SIZE = 144
_HEX_COLOR_LENGTH = 7


class ConfigAggregate:
    VALID_DISPLAY_MODES = frozenset(
        {
            Config.DISPLAY_MODE_SOLID,
            Config.DISPLAY_MODE_ORIGINAL,
            Config.DISPLAY_MODE_TRANSPARENT,
        }
    )
    VALID_ROPING_SELECTION_METHODS = frozenset(
        {Config.ROPING_SELECTION_TOUCHING, Config.ROPING_SELECTION_INCLUSIVE}
    )
    VALID_HOTLINK_TARGETS = frozenset(
        {
            Config.HOTLINK_TARGET_ANNOTATION,
            Config.HOTLINK_TARGET_VIEW,
            Config.HOTLINK_TARGET_MAIN,
        }
    )
    VALID_PDF_PAGE_NAMINGS = frozenset(
        {Config.PDF_PAGE_NAMING_EXTRACTED, Config.PDF_PAGE_NAMING_FILE_NAME}
    )
    VALID_PLAN_TEXTURE_QUALITIES = frozenset(
        {
            Config.PLAN_TEXTURE_QUALITY_LOW,
            Config.PLAN_TEXTURE_QUALITY_BALANCED,
            Config.PLAN_TEXTURE_QUALITY_HIGH,
        }
    )
    VALID_THEMES = frozenset(
        {
            Config.THEME_SYSTEM,
            Config.THEME_DARK,
            Config.THEME_LIGHT,
            *Config.PALETTE_THEMES,
        }
    )
    MIN_AUTO_ZOOM_LEVEL = 0
    MAX_AUTO_ZOOM_LEVEL = 1600
    VALID_MOUSE_SNAP_ANGLES = frozenset({0, 1, 2, 3, 4, 5, 10, 15, 30, 45, 90})
    MIN_CROSSHAIR_LINE_THICKNESS = 1
    MAX_CROSSHAIR_LINE_THICKNESS = 10
    MIN_SNAP_THRESHOLD_PX = 0
    MAX_SNAP_THRESHOLD_PX = 100

    def __init__(
        self,
        repository: IConfigRepository,
        logger: logging.Logger | None = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self.repository = repository
        self._config = Config()
        self._settings_file_was_read = True
        self._changed_before_reading: set[str] = set()
        self._damaged_file_has_no_copy = False
        self._load_config()

    @property
    def display_modes_synced(self) -> bool:
        return self._config.display_modes_synced

    @property
    def display_mode_3d(self) -> str:
        return self._config.display_mode_3d

    @property
    def display_mode_2d(self) -> str:
        return self._config.display_mode_2d

    @property
    def grayscale_enabled(self) -> bool:
        return self._config.grayscale_enabled

    @property
    def roping_selection_method(self) -> str:
        return self._config.roping_selection_method

    @property
    def display_page_index_with_sheet_name(self) -> bool:
        return self._config.display_page_index_with_sheet_name

    @property
    def display_sheet_number_with_sheet_name(self) -> bool:
        return self._config.display_sheet_number_with_sheet_name

    @property
    def hotlink_target(self) -> str:
        return self._config.hotlink_target

    @property
    def show_toolbar_text(self) -> bool:
        return self._config.show_toolbar_text

    @property
    def disable_high_resolution_images(self) -> bool:
        return self._config.disable_high_resolution_images

    @property
    def enable_intelligent_paste(self) -> bool:
        return self._config.enable_intelligent_paste

    @property
    def enable_advanced_mouse_controls(self) -> bool:
        return self._config.enable_advanced_mouse_controls

    @property
    def show_edges(self) -> bool:
        return self._config.show_edges

    @property
    def show_tower_crane(self) -> bool:
        return self._config.show_tower_crane

    @property
    def plan_texture_quality(self) -> str:
        return self._config.plan_texture_quality

    @property
    def default_auto_zoom_level(self) -> int:
        return self._config.default_auto_zoom_level

    @property
    def use_full_window_crosshairs(self) -> bool:
        return self._config.use_full_window_crosshairs

    @property
    def crosshair_color(self) -> str:
        return self._config.crosshair_color

    @property
    def crosshair_line_thickness(self) -> int:
        return self._config.crosshair_line_thickness

    @property
    def allow_add_page_from_takeoff_tab(self) -> bool:
        return self._config.allow_add_page_from_takeoff_tab

    @property
    def mouse_unpressed_snap_angle(self) -> int:
        return self._config.mouse_unpressed_snap_angle

    @property
    def mouse_pressed_snap_angle(self) -> int:
        return self._config.mouse_pressed_snap_angle

    @property
    def snap_to_grid_enabled(self) -> bool:
        return self._config.snap_to_grid_enabled

    @property
    def snap_to_grid_threshold_px(self) -> int:
        return self._config.snap_to_grid_threshold_px

    @property
    def snap_to_pdf_lines_enabled(self) -> bool:
        return self._config.snap_to_pdf_lines_enabled

    @property
    def snap_to_pdf_lines_threshold_px(self) -> int:
        return self._config.snap_to_pdf_lines_threshold_px

    @property
    def snap_to_takeoffs_enabled(self) -> bool:
        return self._config.snap_to_takeoffs_enabled

    @property
    def snap_to_takeoffs_threshold_px(self) -> int:
        return self._config.snap_to_takeoffs_threshold_px

    @property
    def snap_to_right_angle_enabled(self) -> bool:
        return self._config.snap_to_right_angle_enabled

    @property
    def snap_to_right_angle_threshold_px(self) -> int:
        return self._config.snap_to_right_angle_threshold_px

    @property
    def default_text_font(self) -> FontDefinition:
        return self._config.default_text_font

    @property
    def default_area_label_font(self) -> FontDefinition:
        return self._config.default_area_label_font

    @property
    def default_dimension_annotation_font(self) -> FontDefinition:
        return self._config.default_dimension_annotation_font

    @property
    def default_style_label_font(self) -> FontDefinition:
        return self._config.default_style_label_font

    @property
    def default_text_color(self) -> str:
        return self._config.default_text_color

    @property
    def default_area_label_color(self) -> str:
        return self._config.default_area_label_color

    @property
    def default_dimension_annotation_color(self) -> str:
        return self._config.default_dimension_annotation_color

    @property
    def default_style_label_color(self) -> str:
        return self._config.default_style_label_color

    @property
    def default_highlight_color(self) -> str:
        return self._config.default_highlight_color

    @property
    def default_hotlink_color(self) -> str:
        return self._config.default_hotlink_color

    @property
    def inactive_object_color(self) -> str:
        return self._config.inactive_object_color

    @property
    def theme(self) -> str:
        return self._config.theme

    @property
    def has_unsaved_changes(self) -> bool:
        return bool(self._changed_before_reading)

    @property
    def damaged_file_has_no_copy(self) -> bool:
        return self._damaged_file_has_no_copy

    def snapshot(self) -> Config:
        return replace(self._config)

    def _load_config(self) -> None:
        try:
            config = self.repository.load()
            self._apply_config(config)
        except FileNotFoundError:
            self._reset_to_defaults(save=True)
        except (TypeError, ValueError) as exc:
            self._log_invalid_config(exc)
            self._reset_to_defaults(save=True)
        except DamagedSettingsNotCopiedError as exc:
            self._log_unreadable_config(exc)
            self._settings_file_was_read = False
            self._damaged_file_has_no_copy = True
            self._apply_config(exc.readable, save_corrections=False)
        except OSError as exc:
            self._log_unreadable_config(exc)
            self._settings_file_was_read = False
            self._reset_to_defaults(save=False)

    def _log_invalid_config(self, error: Exception) -> None:
        self.logger.error("%s; resetting to defaults", error)

    def _log_unreadable_config(self, error: OSError) -> None:
        self.logger.error("Error reading configuration: %s", error)

    def _apply_config(self, config: Config, *, save_corrections: bool = True) -> None:
        display_mode_3d, mode_3d_changed = self._validated_display_mode(
            config.display_mode_3d,
            "display_mode_3d",
        )
        display_mode_2d, mode_2d_changed = self._validated_display_mode(
            config.display_mode_2d,
            "display_mode_2d",
        )
        display_modes_synced = bool(config.display_modes_synced)
        config_changed = mode_3d_changed or mode_2d_changed
        if display_modes_synced and display_mode_2d != display_mode_3d:
            display_mode_2d = display_mode_3d
            config_changed = True
        choices, choices_changed = self._validated_choice_fields(config)
        if choices_changed:
            config_changed = True
        auto_zoom_level, zoom_changed = self._clamped_int(
            int(config.default_auto_zoom_level),
            self.MIN_AUTO_ZOOM_LEVEL,
            self.MAX_AUTO_ZOOM_LEVEL,
        )
        if zoom_changed:
            config_changed = True
        colors, colors_changed = self._validated_color_fields(config)
        if colors_changed:
            config_changed = True
        fonts, fonts_changed = self._validated_font_fields(config)
        if fonts_changed:
            config_changed = True
        crosshair_line_thickness, crosshair_changed = self._clamped_int(
            int(config.crosshair_line_thickness),
            self.MIN_CROSSHAIR_LINE_THICKNESS,
            self.MAX_CROSSHAIR_LINE_THICKNESS,
        )
        if crosshair_changed:
            config_changed = True
        mouse_unpressed_snap_angle = self._validated_snap_angle(
            config.mouse_unpressed_snap_angle,
            Config.DEFAULT_MOUSE_UNPRESSED_SNAP_ANGLE,
            "mouse_unpressed_snap_angle",
        )
        if mouse_unpressed_snap_angle != config.mouse_unpressed_snap_angle:
            config_changed = True
        mouse_pressed_snap_angle = self._validated_snap_angle(
            config.mouse_pressed_snap_angle,
            Config.DEFAULT_MOUSE_PRESSED_SNAP_ANGLE,
            "mouse_pressed_snap_angle",
        )
        if mouse_pressed_snap_angle != config.mouse_pressed_snap_angle:
            config_changed = True
        snap_thresholds, snap_thresholds_changed = self._validated_snap_thresholds(
            config
        )
        if snap_thresholds_changed:
            config_changed = True
        caption_ids = tuple(
            caption_id
            for caption_id in SUPPORTED_ANNOTATION_CAPTION_IDS
            if caption_id in config.pdf_annotation_caption_ids
        )
        if caption_ids != config.pdf_annotation_caption_ids:
            self.logger.warning(
                CONFIG_AGGREGATE_LOG_INVALID_OR_DUPLICATE_PDF_ANNOTATION_CAPTION
            )
            config_changed = True
        validated = Config(
            theme=choices["theme"],
            pdf_page_naming=choices["pdf_page_naming"],
            plan_texture_quality=choices["plan_texture_quality"],
            display_modes_synced=display_modes_synced,
            display_mode_3d=display_mode_3d,
            display_mode_2d=display_mode_2d,
            grayscale_enabled=bool(config.grayscale_enabled),
            roping_selection_method=choices["roping_selection_method"],
            display_page_index_with_sheet_name=bool(
                config.display_page_index_with_sheet_name
            ),
            display_sheet_number_with_sheet_name=bool(
                config.display_sheet_number_with_sheet_name
            ),
            hotlink_target=choices["hotlink_target"],
            show_toolbar_text=bool(config.show_toolbar_text),
            disable_high_resolution_images=bool(config.disable_high_resolution_images),
            enable_intelligent_paste=bool(config.enable_intelligent_paste),
            enable_advanced_mouse_controls=bool(config.enable_advanced_mouse_controls),
            show_edges=bool(config.show_edges),
            show_tower_crane=bool(config.show_tower_crane),
            default_auto_zoom_level=auto_zoom_level,
            use_full_window_crosshairs=bool(config.use_full_window_crosshairs),
            crosshair_color=colors["crosshair_color"],
            crosshair_line_thickness=crosshair_line_thickness,
            allow_add_page_from_takeoff_tab=bool(
                config.allow_add_page_from_takeoff_tab
            ),
            mouse_unpressed_snap_angle=mouse_unpressed_snap_angle,
            mouse_pressed_snap_angle=mouse_pressed_snap_angle,
            snap_to_grid_enabled=bool(config.snap_to_grid_enabled),
            snap_to_grid_threshold_px=snap_thresholds["snap_to_grid_threshold_px"],
            snap_to_pdf_lines_enabled=bool(config.snap_to_pdf_lines_enabled),
            snap_to_pdf_lines_threshold_px=(
                snap_thresholds["snap_to_pdf_lines_threshold_px"]
            ),
            snap_to_takeoffs_enabled=bool(config.snap_to_takeoffs_enabled),
            snap_to_takeoffs_threshold_px=(
                snap_thresholds["snap_to_takeoffs_threshold_px"]
            ),
            snap_to_right_angle_enabled=bool(config.snap_to_right_angle_enabled),
            snap_to_right_angle_threshold_px=(
                snap_thresholds["snap_to_right_angle_threshold_px"]
            ),
            pdf_annotation_captions_enabled=bool(
                config.pdf_annotation_captions_enabled
            ),
            pdf_annotation_caption_ids=caption_ids,
            html_elevation_callouts_enabled=bool(
                config.html_elevation_callouts_enabled
            ),
            pdf_elevation_callouts_enabled=bool(config.pdf_elevation_callouts_enabled),
            elevation_callout_include_condition=bool(
                config.elevation_callout_include_condition
            ),
            elevation_callout_include_top=bool(config.elevation_callout_include_top),
            elevation_callout_include_bottom=bool(
                config.elevation_callout_include_bottom
            ),
            elevation_callout_include_cubic_yards=bool(
                config.elevation_callout_include_cubic_yards
            ),
            html_elevation_callout_color=colors["html_elevation_callout_color"],
            pdf_elevation_callout_color=colors["pdf_elevation_callout_color"],
            ost_osp_export_drop_condition_elevation=bool(
                config.ost_osp_export_drop_condition_elevation
            ),
            csv_export_drop_condition_elevation=bool(
                config.csv_export_drop_condition_elevation
            ),
            ai_takeoff_enabled=bool(config.ai_takeoff_enabled),
            default_text_font=fonts["default_text_font"],
            default_area_label_font=fonts["default_area_label_font"],
            default_dimension_annotation_font=(
                fonts["default_dimension_annotation_font"]
            ),
            default_style_label_font=fonts["default_style_label_font"],
            default_text_color=colors["default_text_color"],
            default_area_label_color=colors["default_area_label_color"],
            default_dimension_annotation_color=(
                colors["default_dimension_annotation_color"]
            ),
            default_style_label_color=colors["default_style_label_color"],
            default_highlight_color=colors["default_highlight_color"],
            default_hotlink_color=colors["default_hotlink_color"],
            inactive_object_color=colors["inactive_object_color"],
        )
        self._config = validated
        if config_changed and save_corrections:
            try:
                self._save_unless_changed_elsewhere(config)
            except OSError as exc:
                self._log_config_save_failure(exc)
                self.logger.warning("Failed to save corrected config", exc_info=True)

    def _validated_choice_fields(self, config: Config) -> tuple[dict[str, str], bool]:
        changed = False
        roping_selection_method = config.roping_selection_method
        if roping_selection_method not in self.VALID_ROPING_SELECTION_METHODS:
            self._log_invalid_choice(
                "roping_selection_method", Config.DEFAULT_ROPING_SELECTION_METHOD
            )
            roping_selection_method = Config.DEFAULT_ROPING_SELECTION_METHOD
            changed = True
        hotlink_target = config.hotlink_target
        if hotlink_target not in self.VALID_HOTLINK_TARGETS:
            self._log_invalid_choice("hotlink_target", Config.DEFAULT_HOTLINK_TARGET)
            hotlink_target = Config.DEFAULT_HOTLINK_TARGET
            changed = True
        theme = config.theme
        if theme not in self.VALID_THEMES:
            self._log_invalid_choice("theme", Config.DEFAULT_THEME)
            theme = Config.DEFAULT_THEME
            changed = True
        pdf_page_naming = config.pdf_page_naming
        if pdf_page_naming not in self.VALID_PDF_PAGE_NAMINGS:
            self._log_invalid_choice("pdf_page_naming", Config.DEFAULT_PDF_PAGE_NAMING)
            pdf_page_naming = Config.DEFAULT_PDF_PAGE_NAMING
            changed = True
        plan_texture_quality = config.plan_texture_quality
        if plan_texture_quality not in self.VALID_PLAN_TEXTURE_QUALITIES:
            self._log_invalid_choice(
                "plan_texture_quality", Config.DEFAULT_PLAN_TEXTURE_QUALITY
            )
            plan_texture_quality = Config.DEFAULT_PLAN_TEXTURE_QUALITY
            changed = True
        return {
            "roping_selection_method": roping_selection_method,
            "hotlink_target": hotlink_target,
            "theme": theme,
            "pdf_page_naming": pdf_page_naming,
            "plan_texture_quality": plan_texture_quality,
        }, changed

    def _log_invalid_choice(self, field_name: str, default: object) -> None:
        self.logger.warning(
            CONFIG_AGGREGATE_LOG_INVALID_IN_CONFIG_USING_DEFAULT.format(
                field_name=field_name, default=default
            )
        )

    @staticmethod
    def _clamped_int(value: int, minimum: int, maximum: int) -> tuple[int, bool]:
        if value < minimum:
            return minimum, True
        if value > maximum:
            return maximum, True
        return value, False

    def _log_config_save_failure(self, error: OSError) -> None:
        self.logger.error("Error saving configuration: %s", error)

    def _reset_to_defaults(self, save: bool) -> None:
        self._config = Config()
        if save:
            try:
                self._save_unless_changed_elsewhere(None)
            except OSError as exc:
                self.logger.error(
                    "Failed to save default configuration to %s: %s",
                    self.repository.config_path,
                    exc,
                    exc_info=True,
                )

    def _save_unless_changed_elsewhere(self, read_before: Config | None) -> None:
        with self.repository.saving_alone():
            try:
                stored = self.repository.load()
            except (FileNotFoundError, TypeError, ValueError):
                stored = read_before
            if stored != read_before:
                self._apply_config(stored, save_corrections=False)
            self.repository.save(self._config)

    def update_options(
        self,
        config: Config,
        chosen: Set[str] = frozenset(),
        *,
        keep_unsaved: bool = False,
        replace_stored: bool = False,
    ) -> list[str]:
        previous_config = self._config
        self._apply_config(config, save_corrections=False)
        settings = self._config.to_dict().keys()
        changed = (
            list(settings) if replace_stored else self._changed_since(previous_config)
        )
        if self._settings_file_was_read:
            if changed or self._changed_before_reading:
                self._save_changed(previous_config, changed, keep_unsaved=keep_unsaved)
        elif changed or chosen:
            self._changed_before_reading.update(changed, settings & chosen)
            self._save_into_stored_settings()
        return self._changed_since(previous_config)

    def _save_changed(
        self, previous_config: Config, changed: list[str], *, keep_unsaved: bool
    ) -> None:
        waiting = set(self._changed_before_reading)
        self._changed_before_reading.update(changed)
        own_settings = self._config
        try:
            self._merge_into_stored_settings()
        except OSError as exc:
            if changed and not keep_unsaved:
                self._log_config_save_failure(exc)
                self._changed_before_reading = waiting
                self._config = previous_config
                raise
            self._keep_in_memory(exc)
        else:
            if not waiting:
                self._config = own_settings
            self._forget_kept_changes()

    def _changed_since(self, previous_config: Config) -> list[str]:
        previous = previous_config.to_dict()
        return [
            key
            for key, value in self._config.to_dict().items()
            if previous[key] != value
        ]

    def _save_into_stored_settings(self) -> None:
        try:
            self._merge_into_stored_settings()
        except OSError as exc:
            self._keep_in_memory(exc)
        else:
            self._settings_file_was_read = True
            self._forget_kept_changes()

    def _merge_into_stored_settings(self) -> None:
        in_memory = self._config
        changes = {
            key: value
            for key, value in in_memory.to_dict().items()
            if key in self._changed_before_reading
        }
        try:
            with self.repository.saving_alone():
                stored = self._stored_settings()
                merged = Config.from_dict({**stored.to_dict(), **changes})
                if "display_mode_2d" in changes:
                    self._keep_2d_mode(merged, synced=in_memory.display_modes_synced)
                self._apply_config(merged, save_corrections=False)
                self.repository.save(self._config)
        except OSError:
            self._config = in_memory
            raise

    @staticmethod
    def _keep_2d_mode(merged: Config, *, synced: bool) -> None:
        if merged.display_mode_2d == merged.display_mode_3d:
            return
        if synced:
            merged.display_mode_3d = merged.display_mode_2d
        else:
            merged.display_modes_synced = False

    def _keep_in_memory(self, error: OSError) -> None:
        self._damaged_file_has_no_copy = isinstance(
            error, DamagedSettingsNotCopiedError
        )
        self.logger.warning(
            CONFIG_AGGREGATE_LOG_SETTINGS_ARE_KEPT_IN_MEMORY_ONLY,
            ", ".join(
                key
                for key in self._config.to_dict()
                if key in self._changed_before_reading
            ),
            error,
        )

    def _forget_kept_changes(self) -> None:
        self._damaged_file_has_no_copy = False
        self._changed_before_reading.clear()

    def _stored_settings(self) -> Config:
        try:
            return self.repository.load()
        except (FileNotFoundError, TypeError, ValueError):
            return self._config

    def _validated_snap_angle(self, value: int, default: int, field_name: str) -> int:
        angle = int(value)
        if angle in self.VALID_MOUSE_SNAP_ANGLES:
            return angle
        self._log_invalid_choice(field_name, default)
        return default

    def _validated_display_mode(self, value: str, field_name: str) -> tuple[str, bool]:
        display_mode = str(value)
        if display_mode in self.VALID_DISPLAY_MODES:
            return display_mode, False
        self._log_invalid_choice(field_name, Config.DEFAULT_DISPLAY_MODE)
        return Config.DEFAULT_DISPLAY_MODE, True

    def _validated_snap_threshold_px(
        self, value: int, default: int, field_name: str
    ) -> int:
        threshold = int(value)
        if self.MIN_SNAP_THRESHOLD_PX <= threshold <= self.MAX_SNAP_THRESHOLD_PX:
            return threshold
        self._log_invalid_choice(field_name, default)
        return default

    def _validated_snap_thresholds(self, config: Config) -> tuple[dict[str, int], bool]:
        raw_thresholds = {
            "snap_to_grid_threshold_px": config.snap_to_grid_threshold_px,
            "snap_to_pdf_lines_threshold_px": config.snap_to_pdf_lines_threshold_px,
            "snap_to_takeoffs_threshold_px": config.snap_to_takeoffs_threshold_px,
            "snap_to_right_angle_threshold_px": (
                config.snap_to_right_angle_threshold_px
            ),
        }
        validated = {}
        changed = False
        for field_name, value in raw_thresholds.items():
            threshold = self._validated_snap_threshold_px(
                value,
                Config.DEFAULT_SNAP_THRESHOLD_PX,
                field_name,
            )
            validated[field_name] = threshold
            if threshold != value:
                changed = True
        return validated, changed

    def _validated_color_fields(self, config: Config) -> tuple[dict[str, str], bool]:
        color_fields = (
            (
                "crosshair_color",
                config.crosshair_color,
                Config.DEFAULT_CROSSHAIR_COLOR,
            ),
            (
                "html_elevation_callout_color",
                config.html_elevation_callout_color,
                Config.DEFAULT_ELEVATION_CALLOUT_COLOR,
            ),
            (
                "pdf_elevation_callout_color",
                config.pdf_elevation_callout_color,
                Config.DEFAULT_ELEVATION_CALLOUT_COLOR,
            ),
            (
                "default_text_color",
                config.default_text_color,
                Config.DEFAULT_TEXT_COLOR,
            ),
            (
                "default_area_label_color",
                config.default_area_label_color,
                Config.DEFAULT_AREA_LABEL_COLOR,
            ),
            (
                "default_dimension_annotation_color",
                config.default_dimension_annotation_color,
                Config.DEFAULT_DIMENSION_ANNOTATION_COLOR,
            ),
            (
                "default_style_label_color",
                config.default_style_label_color,
                Config.DEFAULT_STYLE_LABEL_COLOR,
            ),
            (
                "default_highlight_color",
                config.default_highlight_color,
                Config.DEFAULT_HIGHLIGHT_COLOR,
            ),
            (
                "default_hotlink_color",
                config.default_hotlink_color,
                Config.DEFAULT_HOTLINK_COLOR,
            ),
            (
                "inactive_object_color",
                config.inactive_object_color,
                Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            ),
        )
        colors = {}
        changed = False
        for field_name, raw_color, default in color_fields:
            color = self._validated_hex_color(raw_color, default, field_name)
            colors[field_name] = color
            if color != raw_color:
                changed = True
        return colors, changed

    def _validated_font_fields(
        self, config: Config
    ) -> tuple[dict[str, FontDefinition], bool]:
        font_fields = (
            ("default_text_font", config.default_text_font, Config.DEFAULT_TEXT_FONT),
            (
                "default_area_label_font",
                config.default_area_label_font,
                Config.DEFAULT_AREA_LABEL_FONT,
            ),
            (
                "default_dimension_annotation_font",
                config.default_dimension_annotation_font,
                Config.DEFAULT_DIMENSION_ANNOTATION_FONT,
            ),
            (
                "default_style_label_font",
                config.default_style_label_font,
                Config.DEFAULT_STYLE_LABEL_FONT,
            ),
        )
        fonts: dict[str, FontDefinition] = {}
        changed = False
        for field_name, value, default in font_fields:
            font, font_changed = self._validated_font_definition(
                value, default, field_name
            )
            fonts[field_name] = font
            changed = changed or font_changed
        return fonts, changed

    def _validated_font_definition(
        self,
        value: FontDefinition,
        default: FontDefinition,
        field_name: str,
    ) -> tuple[FontDefinition, bool]:
        valid = (
            isinstance(value, FontDefinition)
            and isinstance(value.family, str)
            and bool(value.family.strip())
            and isinstance(value.style_name, str)
            and bool(value.style_name.strip())
            and type(value.point_size) is int
            and 1 <= value.point_size <= _MAX_FONT_POINT_SIZE
            and type(value.weight) is int
            and value.weight in (400, 700)
            and type(value.italic) is bool
            and type(value.underline) is bool
        )
        if not valid:
            self.logger.warning(
                CONFIG_AGGREGATE_LOG_INVALID_IN_CONFIG_USING_CANONICAL_DEFAULT.format(
                    field_name=field_name
                )
            )
            return default, True
        normalized = replace(
            value,
            family=value.family.strip(),
            style_name=value.style_name.strip(),
        )
        return normalized, normalized != value

    def _validated_hex_color(self, value: str, default: str, field_name: str) -> str:
        color = value.strip() if isinstance(value, str) else ""
        if (
            len(color) == _HEX_COLOR_LENGTH
            and color[0] == "#"
            and all(ch in "0123456789abcdefABCDEF" for ch in color[1:])
        ):
            return color.lower()
        self._log_invalid_choice(field_name, default)
        return default
