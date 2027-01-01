# Application windows
MAIN_WINDOW_TITLE = "OST Visualizer"
ANNOTATION_WINDOW_TITLE = "Annotation Window"
VIEW_WINDOW_TITLE = "View Window"
ANNOTATION_VIEW_WINDOW_ACTION_LABEL = "Annotation and View Window"
DETACH_3D_VIEW_TOOLTIP = "Detach 3D view"
# Toolbars
SHOW_TOOLBARS_MENU_TITLE = "Show Toolbars"
MAIN_TOOLBAR_LABEL = "Main"
VIEW_TOOLBAR_LABEL = "View"
TAKEOFF_TOOLS_TOOLBAR_LABEL = "Takeoff Tools"
OVERLAY_TOOLBAR_LABEL = "Overlay"
PAN_PANEL_LABEL = "Pan"
CONDITIONS_PANEL_LABEL = "Conditions"
LAYERS_PANEL_LABEL = "Layers"
NAVIGATION_TOOLBAR_LABEL = "Navigation"
TOOLS_TOOLBAR_LABEL = "Tools"
ANNOTATION_TOOLBAR_LABEL = "Annotation"
ZOOM_TOOLBAR_LABEL = "Zoom"
SETTINGS_TOOLBAR_LABEL = "Settings"
DOCK_HOST_TOOLTIP_CLOSE = "Close"
DOCK_HOST_TOOLTIP_DETACH = "Detach"
DOCK_HOST_TOOLTIP_ATTACH = "Dock"
DOCK_HOST_TOOLTIP_HIDE_AT_EDGE = "Hide at the edge"
DOCK_HOST_TOOLTIP_KEEP_OPEN = "Keep open"
# 3D view
VIEWER_2D_LABEL = "2D View"
VIEWER_2D_TOOLTIP = "2D plan view"
VIEWER_3D_TOOLTIP = "3D mesh view"
SECTION_CUT_NORTH_SOUTH_LABEL = "Cut north-south"
SECTION_CUT_EAST_WEST_LABEL = "Cut east-west"
SECTION_CUT_NORTH_SOUTH_TOOLTIP = (
    "Cut the 3D view with a plane across the plan's north-south axis; "
    "drag to the right end to turn it off."
)
SECTION_CUT_EAST_WEST_TOOLTIP = (
    "Cut the 3D view with a plane across the plan's east-west axis; "
    "drag to the right end to turn it off."
)
SECTION_CUT_OFF_TEXT = "off"
EDGES_TOGGLE_LABEL = "Edges"
EDGES_TOGGLE_TOOLTIP = "Draw object edges in the 3D view and in HTML exports."
PLAN_TILES_LOG_TILE_FAILED = (
    "Plan tile rendering failed for '{file_name}'; the coarser plan stays visible"
)
TOWER_CRANE_TOGGLE_LABEL = "Tower crane"
TOWER_CRANE_TOGGLE_TOOLTIP = (
    "Show the tower crane on count takeoffs whose condition notes contain "
    '"[crane]". The crane is visual only; the footing counts as usual.'
)
# Plan view tools and navigation
ACTION_PREVIOUS_PAGE_LABEL = "Previous Page"
ACTION_NEXT_PAGE_LABEL = "Next Page"
ACTION_PREVIOUS_PAGE_TOOLTIP = "Previous page"
ACTION_NEXT_PAGE_TOOLTIP = "Next page"
ACTION_SELECT_LABEL = "Select"
ACTION_PLACE_LABEL = "Place"
ACTION_ORBIT_LABEL = "Orbit"
ACTION_PAN_LABEL = "Pan"
ACTION_DIMENSION_LABEL = "Dimension"
ACTION_HOTLINK_LABEL = "Hotlink"
ACTION_NAMED_VIEW_LABEL = "Named View"
ACTION_TEXT_ANNOTATION_LABEL = "Text"
ACTION_HIGHLIGHT_ANNOTATION_LABEL = "Highlight"
ACTION_ARROW_ANNOTATION_LABEL = "Arrow"
ACTION_LINE_ANNOTATION_LABEL = "Line"
ACTION_RECTANGLE_ANNOTATION_LABEL = "Rectangle"
ACTION_OVAL_ANNOTATION_LABEL = "Oval"
ACTION_POLYGON_ANNOTATION_LABEL = "Polygon"
ACTION_CLOUD_ANNOTATION_LABEL = "Cloud"
ACTION_INK_ANNOTATION_LABEL = "Ink"
ACTION_ZOOM_LABEL = "Zoom"
ACTION_RESET_VIEW_LABEL = "Reset View"
ACTION_ZOOM_IN_LABEL = "Zoom In"
ACTION_ZOOM_OUT_LABEL = "Zoom Out"
ACTION_MOVE_OVERLAY_IMAGE_LABEL = "Move Overlay Image"
ACTION_ALIGN_OVERLAY_IMAGE_LABEL = "Align Overlay Image"
ACTION_RESET_OVERLAY_IMAGE_LABEL = "Reset Overlay Image"
ACTION_SELECT_OVERLAY_IMAGE_LABEL = "Select Overlay Image"
ACTION_SHOW_OVERLAY_IMAGE_LABEL = "Show Overlay Image"
ACTION_SHOW_ORIGINAL_IMAGE_LABEL = "Show Original Image"
ACTION_SELECT_TOOLTIP = "Select"
ACTION_PLACE_TOOLTIP = "Takeoff"
ACTION_ORBIT_TOOLTIP = "Orbit"
ACTION_PAN_TOOLTIP = "Pan"
ACTION_DIMENSION_TOOLTIP = "Dimension"
ACTION_HOTLINK_TOOLTIP = "Hotlink"
ACTION_NAMED_VIEW_TOOLTIP = "Named view"
ACTION_TEXT_ANNOTATION_TOOLTIP = "Text"
ACTION_HIGHLIGHT_ANNOTATION_TOOLTIP = "Highlight"
ACTION_ARROW_ANNOTATION_TOOLTIP = "Arrow"
ACTION_LINE_ANNOTATION_TOOLTIP = "Line"
ACTION_RECTANGLE_ANNOTATION_TOOLTIP = "Rectangle"
ACTION_OVAL_ANNOTATION_TOOLTIP = "Oval"
ACTION_POLYGON_ANNOTATION_TOOLTIP = "Polygon"
ACTION_CLOUD_ANNOTATION_TOOLTIP = "Cloud"
ACTION_INK_ANNOTATION_TOOLTIP = "Ink"
ACTION_ZOOM_TOOLTIP = "Zoom"
ACTION_RESET_VIEW_TOOLTIP = "Reset view"
ACTION_ZOOM_IN_TOOLTIP = "Zoom in"
ACTION_ZOOM_OUT_TOOLTIP = "Zoom out"
ACTION_MOVE_OVERLAY_IMAGE_TOOLTIP = "Move Overlay"
ACTION_ALIGN_OVERLAY_IMAGE_TOOLTIP = "Align Overlay"
ACTION_RESET_OVERLAY_IMAGE_TOOLTIP = "Reset Overlay"
ACTION_SELECT_OVERLAY_IMAGE_TOOLTIP = "Add Overlay"
ACTION_REMOVE_OVERLAY_IMAGE_TOOLTIP = "Remove Overlay"
NAMED_VIEWS_TOOLTIP = "Named views"
SCALE_LABEL = "Scale"
SCALE_TOOLTIP = "Scale"
VIEW_LABEL = "View"
# Conditions
NOTES_TAG_WARNING_TITLE = "Notes Tag"
# Options dialog
OPTIONS_DIALOG_TITLE = "Options"
OPTIONS_TAB_OPTIONS = "Options"
OPTIONS_TAB_FONTS_COLORS = "Fonts/Colors"
OPTIONS_TAB_EXPORT = "Export"
OPTIONS_TAB_MCP_SETUP = "MCP Setup"
OPTIONS_GROUP_PREFERENCES = "Preferences"
OPTIONS_GROUP_SNAP_SETTINGS = "Snap Settings"
OPTIONS_GROUP_CONFIRMATIONS = "Confirmations"
OPTIONS_GROUP_AUTO_ZOOM = "Default Auto-Zoom Level"
OPTIONS_GROUP_PDF_ANNOTATION_CAPTIONS = "PDF Annotation Captions"
OPTIONS_GROUP_ELEVATION_CALLOUTS = "Elevation Callouts"
OPTIONS_GROUP_CONDITION_NAMES = "Condition Names"
OPTIONS_DEFERRED_TOOLTIP = "This option is planned but is not available yet."
OPTIONS_LABEL_RESET_ALL_SETTINGS = "Reset All Settings"
OPTIONS_LABEL_ENABLE_PDF_ANNOTATION_CAPTIONS = "Enable PDF annotation captions"
OPTIONS_LABEL_INCLUDE_HTML_ELEVATION_CALLOUTS = (
    "Include elevation callouts in HTML export"
)
OPTIONS_LABEL_INCLUDE_PDF_ELEVATION_CALLOUTS = (
    "Include elevation callouts in PDF export"
)
OPTIONS_LABEL_OST_OSP_DROP_ELEVATION = (
    "Drop elevations from condition names in OST/OSP exports"
)
OPTIONS_LABEL_CSV_DROP_ELEVATION = (
    "Drop elevations from condition names in Summary CSV exports"
)
OPTIONS_WARNING_TITLE_DROP_ELEVATION = "Drop Elevations from Condition Names"
OPTIONS_WARNING_OST_OSP_DROP_ELEVATION = (
    "Exported OST and OSP files will lose all elevation data: every condition "
    "name is written without its elevation. Importing such a file back into a "
    "project leaves every element without its elevation.\n\n"
    "This option is intended for On-Screen Takeoff users who expect condition "
    "names without elevations. 3D (OBJ, DXF, FBX), HTML and PDF exports are "
    "unchanged.\n\n"
    "Turn this option on?"
)
OPTIONS_WARNING_CSV_DROP_ELEVATION = (
    "Summary CSV exports will write condition names without their elevation. "
    "Use this only for templates that expect CSV data without elevations.\n\n"
    "OST/OSP exports, 3D (OBJ, DXF, FBX), HTML and PDF exports are unchanged by "
    "this option.\n\n"
    "Turn this option on?"
)
OPTIONS_LABEL_ELEVATION_CALLOUT_CONDITION = "Condition"
OPTIONS_LABEL_ELEVATION_CALLOUT_TOP = "Top elevation"
OPTIONS_LABEL_ELEVATION_CALLOUT_BOTTOM = "Bottom elevation"
OPTIONS_LABEL_ELEVATION_CALLOUT_CUBIC_YARDS = "Cubic yards"
OPTIONS_LABEL_HTML_ELEVATION_CALLOUT_COLOR = "HTML text color"
OPTIONS_LABEL_PDF_ELEVATION_CALLOUT_COLOR = "PDF text color"
OPTIONS_LABEL_SHOW_TOOLBAR_TEXT = "Show text on selected toolbars"
OPTIONS_LABEL_TAKEOFF_DISPLAY_MODE_SYNC = "Sync 2D/3D display modes"
OPTIONS_LABEL_TAKEOFF_DISPLAY_MODE_3D = "3D display mode:"
OPTIONS_LABEL_TAKEOFF_DISPLAY_MODE_2D = "2D display mode:"
OPTIONS_LABEL_DISPLAY_MODE_TRANSPARENT = "Transparent"
OPTIONS_LABEL_DISPLAY_MODE_SOLID = "Solid"
OPTIONS_LABEL_DISPLAY_MODE_ORIGINAL = "Original"
OPTIONS_LABEL_GRAYSCALE = "Grayscale"
OPTIONS_LABEL_EDGES = "Edges"
OPTIONS_TOOLTIP_EDGES = "Draw object edges in the 3D view and in HTML exports."
OPTIONS_LABEL_TOWER_CRANE = "Tower crane"
OPTIONS_TOOLTIP_TOWER_CRANE = (
    "Show the tower crane on count takeoffs whose condition notes contain "
    '"[crane]" in the 3D view and in HTML exports.'
)
OPTIONS_LABEL_PLAN_QUALITY = "3D plan quality:"
OPTIONS_LABEL_PLAN_QUALITY_LOW = "Low ({memory_mb} MB)"
OPTIONS_LABEL_PLAN_QUALITY_BALANCED = "Balanced ({memory_mb} MB)"
OPTIONS_LABEL_PLAN_QUALITY_HIGH = "High ({memory_mb} MB)"
OPTIONS_TOOLTIP_PLAN_QUALITY = (
    "How sharp the drawing under the 3D model stays when you zoom in; "
    "higher quality uses more graphics memory."
)
OPTIONS_LABEL_ROPING_METHOD = "Roping method for object selection:"

OPTIONS_LABEL_ROPING_TOUCHING = "Touching"
OPTIONS_LABEL_ROPING_INCLUSIVE = "Inclusive"
OPTIONS_LABEL_HOTLINK_TARGET = "Open hotlinks in:"
OPTIONS_LABEL_HOTLINK_VIEW = "View"
OPTIONS_LABEL_HOTLINK_ANNOTATION = "Annotation"
OPTIONS_LABEL_HOTLINK_MAIN = "Main"
OPTIONS_LABEL_PDF_PAGE_NAMING = "Name imported PDF pages:"
OPTIONS_LABEL_PDF_PAGE_NAMING_EXTRACTED = "Extracted page name"
OPTIONS_LABEL_PDF_PAGE_NAMING_FILE_NAME = "File name"
OPTIONS_TOOLTIP_PDF_PAGE_NAMING = (
    "Name pages added from PDF files on the cover sheet after the page name "
    "stored in the PDF or after the file name. Existing pages keep their names."
)
OPTIONS_LABEL_PAGE_INDEX = "Display page index with sheet name"
OPTIONS_LABEL_SHEET_NUMBER = "Display sheet number with sheet name"
OPTIONS_LABEL_DISABLE_HIGH_RESOLUTION_IMAGES = "Disable high resolution images"
OPTIONS_LABEL_INTELLIGENT_PASTE = "Enable intelligent paste"
OPTIONS_LABEL_ADVANCED_MOUSE_CONTROLS = "Enable advanced mouse controls"
OPTIONS_LABEL_FULL_WINDOW_CROSSHAIRS = "Use full-window crosshairs for mouse takeoff"
OPTIONS_LABEL_CROSSHAIR_COLOR = "Crosshair color:"
OPTIONS_LABEL_CROSSHAIR_LINE_THICKNESS = "Crosshair line thickness:"
OPTIONS_LABEL_ALLOW_ADD_PAGE_FROM_TAKEOFF = "Allow adding new page from Takeoff tab"
OPTIONS_LABEL_AUTO_ZOOM_OFF = "Set to zero to turn off"
OPTIONS_LABEL_SNAP_TO_GRID = "Snap to grid"
OPTIONS_LABEL_SNAP_TO_PDF_LINES = "Snap to PDF lines"
OPTIONS_LABEL_SNAP_TO_TAKEOFFS = "Snap to takeoffs"
OPTIONS_LABEL_SNAP_TO_RIGHT_ANGLE = "Snap to right angle"
OPTIONS_LABEL_SNAP_THRESHOLD_PX = "Threshold"
OPTIONS_DEFERRED_PREFERENCE_CHECKS = ("Enable Active Area filter in Print Preview",)
OPTIONS_MOUSE_SNAP_ANGLE_LABELS = (
    "Mouse unpressed angle:",
    "Mouse pressed angle:",
)
OPTIONS_DEFERRED_CONFIRMATION_CHECKS = ("Turn on all confirmation dialogs",)
# Dialogs, module dialogs.about_dialog
ABOUT_DIALOG_TITLE_ABOUT_OST_VISUALIZER = "About OST Visualizer"
ABOUT_DIALOG_LABEL_LEARN_MORE_ABOUT_OST_VISUALIZER = "Learn more about OST Visualizer"
ABOUT_DIALOG_BUTTON_CLOSE = "Close"
ABOUT_DIALOG_LABEL_CREATOR = "Fabian J"
ABOUT_DIALOG_LABEL_VERSION = "Version {version}"
ABOUT_DIALOG_LABEL_DESCRIPTION = (
    "View and analyze On-Screen Takeoff projects in 2D and 3D."
)
ABOUT_DIALOG_TITLE_HIGHLIGHTS = "Highlights"
ABOUT_DIALOG_ITEMS_HIGHLIGHTS = (
    "Interactive 2D plan view with annotations overlaid on PDF sheets",
    "Open and browse multiple project files at the same time",
    "3D visualization, editing and export (with commercial license)",
)
ABOUT_DIALOG_TITLE_CREDITS = "Credits"
ABOUT_DIALOG_LABEL_CREATED_BY = "Created by {creator}"
ABOUT_DIALOG_LABEL_COPYRIGHT = "© {year} {creator}. Licensed under {license}."
ABOUT_DIALOG_LABEL_ELASTIC_LICENSE = "Elastic License 2.0"
ABOUT_DIALOG_TITLE_THIRD_PARTY_LIBRARIES = "Third-Party Libraries"
ABOUT_DIALOG_HEADER_LIBRARY = "Library"
ABOUT_DIALOG_HEADER_LICENSE = "License"
ABOUT_DIALOG_HEADER_AUTHOR_NOTICE = "Author/Notice"
ABOUT_DIALOG_ITEMS_THIRD_PARTY_LIBRARIES = (
    ("PySide6 (Qt for Python)", "LGPL v3", "© The Qt Company Ltd."),
    ("pyodbc", "MIT", "© Michael Kleehammer"),
    ("nanobind", "BSD 3-Clause", "© Wenzel Jakob"),
    ("Manifold", "Apache 2.0", "© The Manifold Authors"),
    ("GLM", "MIT", "© G-Truc Creation"),
    ("PDFium", "Apache 2.0", "© The Chromium Authors"),
    ("QPDF", "Apache 2.0", "© Jay Berkenbilt"),
    ("GLAD", "MIT", "© David Herberth"),
    ("earcut.hpp", "ISC", "© Mapbox"),
    ("Clipper2", "Boost 1.0", "© Angus Johnson"),
    ("Nuitka", "Apache 2.0", "© Kay Hayen"),
    ("cgltf", "MIT", "© Johannes Kuhlmann"),
    ("qt-themes (theme colors)", "MIT", "© Beat Reichenbach"),
)
ABOUT_DIALOG_TITLE_3D_MODELS = "3D Models"
ABOUT_DIALOG_LABEL_MODEL_CREDIT = (
    '"{title}" by {author} on {site}, licensed under {license}. Modified: {modified}.'
)
# Dialogs, module dialogs.keyboard_shortcuts_dialog
KEYBOARD_SHORTCUTS_DIALOG_TITLE_KEYBOARD_SHORTCUTS = "Keyboard Shortcuts"
KEYBOARD_SHORTCUTS_DIALOG_HEADER_ACTION = "Action"
KEYBOARD_SHORTCUTS_DIALOG_HEADER_KEYS = "Keys"
KEYBOARD_SHORTCUTS_DIALOG_HEADER_CONTEXT = "Context"
KEYBOARD_SHORTCUTS_DIALOG_PLACEHOLDER_FILTER = "Filter by action, key or category"
KEYBOARD_SHORTCUTS_DIALOG_BUTTON_CLOSE = "Close"
# Managers, module managers.shortcut_registry
SHORTCUTS_LABEL_CATEGORY_FILE = "File"
SHORTCUTS_LABEL_CATEGORY_EDIT = "Edit"
SHORTCUTS_LABEL_CATEGORY_SELECTION = "Selection"
SHORTCUTS_LABEL_CATEGORY_VIEW = "View"
SHORTCUTS_LABEL_CATEGORY_NAVIGATION = "Navigation"
SHORTCUTS_LABEL_CATEGORY_TAKEOFFS_AND_TOOLS = "Takeoffs and tools"
SHORTCUTS_LABEL_CATEGORY_3D_VIEW = "3D view"
SHORTCUTS_LABEL_CATEGORY_DIALOGS = "Dialogs and panels"
SHORTCUTS_LABEL_CATEGORY_PLAN_VIEW_MOUSE = "Mouse in the plan view"
SHORTCUTS_LABEL_CATEGORY_3D_VIEW_MOUSE = "Mouse in the 3D view"
SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW = "Main window"
SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS = "Main window and detached windows"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_WITH_SELECTION = "Plan view, with items selected"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ACTIVE_TOOL = (
    "Plan view, during a tool, placement, paste or text edit"
)
SHORTCUTS_LABEL_CONTEXT_3D_VIEW_WITH_SELECTION = "3D view, with items selected"
SHORTCUTS_LABEL_CONTEXT_POPUP_PANELS = "Popup panels"
SHORTCUTS_LABEL_CONTEXT_COVER_SHEET_PATH = "Cover Sheet, while editing an image path"
SHORTCUTS_LABEL_CONTEXT_PROJECTS_LIST = "Projects list"
SHORTCUTS_LABEL_CONTEXT_PROJECT_FILTER_BOX = "Projects filter box"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW = "Plan view"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE = (
    "Plan view, with advanced mouse controls on"
)
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL = "Plan view, Select tool"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL_ADVANCED_MOUSE = (
    "Plan view, Select tool, with advanced mouse controls on"
)
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ZOOM_TOOL_ADVANCED_MOUSE = (
    "Plan view, Zoom tool or Ctrl held, with advanced mouse controls on"
)
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_PLACING = "Plan view, while placing"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_DRAGGING = "Plan view, while dragging items"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ROTATING = "Plan view, while rotating"
SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ALIGNING_OVERLAY = (
    "Plan view, while aligning the overlay image"
)
SHORTCUTS_LABEL_CONTEXT_3D_VIEW = "3D view"
SHORTCUTS_LABEL_CONTEXT_3D_VIEW_ZOOM_TOOL = "3D view, Zoom tool"
SHORTCUTS_LABEL_ACTION_ADJUST_PAGE_IMAGES = "Adjust page images"
SHORTCUTS_LABEL_ACTION_ROTATE_HANDLE = "Show or hide the rotate handle"
SHORTCUTS_LABEL_ACTION_SLOPE_ROTATE_HANDLE = "Show or hide the slope rotate handle"
SHORTCUTS_LABEL_ACTION_CANCEL_ACTIVE_TOOL = "Cancel the active tool or the last step"
SHORTCUTS_LABEL_ACTION_MOVE_SELECTION = "Move the selected items by the snap increment"
SHORTCUTS_LABEL_ACTION_APPLY_OVERLAY_ALIGNMENT = "Apply the overlay alignment"
SHORTCUTS_LABEL_ACTION_REMOVE_LAST_ALIGNMENT_POINT = "Remove the last alignment point"
SHORTCUTS_LABEL_ACTION_DELETE_3D_SELECTION = "Delete the selected items"
SHORTCUTS_LABEL_ACTION_CLOSE_PANEL = "Close the panel"
SHORTCUTS_LABEL_ACTION_CANCEL_PATH_EDIT = "Cancel editing the image path"
SHORTCUTS_LABEL_ACTION_FIND_PROJECT_BY_NAME = "Find a project by name"
SHORTCUTS_LABEL_ACTION_CLEAR_FILTER_BOX = "Clear the filter box"
SHORTCUTS_LABEL_ACTION_ZOOM_CURSOR = "Show the zoom cursor"
SHORTCUTS_LABEL_ACTION_SCROLL_VERTICALLY = (
    "Scroll up and down, or zoom with the Zoom tool"
)
SHORTCUTS_LABEL_ACTION_SCROLL_HORIZONTALLY = "Scroll left and right"
SHORTCUTS_LABEL_ACTION_TOGGLE_ZOOM_TOOL = "Turn the Zoom tool on or off"
SHORTCUTS_LABEL_ACTION_ZOOM_OUT = "Zoom out"
SHORTCUTS_LABEL_ACTION_ZOOM_IN_OR_TO_BOX = "Zoom in, or zoom to a box when dragged"
SHORTCUTS_LABEL_ACTION_TOGGLE_IN_SELECTION = "Add to or remove from the selection"
SHORTCUTS_LABEL_ACTION_SELECT_IN_BOX = "Select the items in a box"
SHORTCUTS_LABEL_ACTION_PRESSED_SNAP_ANGLE = "Use the mouse pressed snap angle"
SHORTCUTS_LABEL_ACTION_MOVE_WITHOUT_SNAPPING = "Move without snapping"
SHORTCUTS_LABEL_ACTION_ROTATE_FREELY = "Rotate freely"
SHORTCUTS_LABEL_ACTION_ROTATE_IN_45_DEGREE_STEPS = "Rotate in 45 degree steps"
SHORTCUTS_LABEL_ACTION_ORBIT = "Orbit, or pan with the Pan tool"
SHORTCUTS_LABEL_ACTION_PAN_OR_ORBIT = "Pan, or orbit with the Pan tool"
SHORTCUTS_LABEL_ACTION_ADD_TO_SELECTION = "Add to the selection"
SHORTCUTS_LABEL_ACTION_ZOOM_IN_OR_OUT = "Zoom in, or zoom out with the right button"
SHORTCUTS_LABEL_KEYS_ARROW_KEYS = "Arrow keys"
SHORTCUTS_LABEL_KEYS_HOLD_CTRL = "Hold Ctrl"
SHORTCUTS_LABEL_KEYS_HOLD_SHIFT = "Hold Shift"
SHORTCUTS_LABEL_GESTURE_WHEEL = "Wheel"
SHORTCUTS_LABEL_GESTURE_CTRL_WHEEL = "Ctrl+wheel"
SHORTCUTS_LABEL_GESTURE_SHIFT_WHEEL = "Shift+wheel"
SHORTCUTS_LABEL_GESTURE_MIDDLE_CLICK = "Middle-click"
SHORTCUTS_LABEL_GESTURE_MIDDLE_DRAG = "Middle-drag"
SHORTCUTS_LABEL_GESTURE_RIGHT_DRAG = "Right-drag"
SHORTCUTS_LABEL_GESTURE_RIGHT_CLICK = "Right-click"
SHORTCUTS_LABEL_GESTURE_LEFT_DRAG = "Left-drag"
SHORTCUTS_LABEL_GESTURE_CTRL_CLICK = "Ctrl+click"
SHORTCUTS_LABEL_GESTURE_SHIFT_OR_CTRL_CLICK = "Shift+click or Ctrl+click"
SHORTCUTS_LABEL_GESTURE_DRAG = "Drag"
SHORTCUTS_LABEL_GESTURE_CLICK_OR_RIGHT_CLICK = "Click or right-click"
# Dialogs, module dialogs.adjust_images_dialog
ADJUST_IMAGES_DIALOG_TITLE_ADJUST_IMAGES = "Adjust Images"
ADJUST_IMAGES_DIALOG_OPTION_APPLY_TO_ALL_PAGES = "Apply to all pages"
ADJUST_IMAGES_DIALOG_GROUP_ORIENTATION = "Orientation"
ADJUST_IMAGES_DIALOG_OPTION_FLIP_HORIZONTALLY = "Flip horizontally"
ADJUST_IMAGES_DIALOG_OPTION_FLIP_VERTICALLY = "Flip vertically"
ADJUST_IMAGES_DIALOG_GROUP_VISUALIZATION = "Visualization"
ADJUST_IMAGES_DIALOG_OPTION_INVERT = "Invert"
ADJUST_IMAGES_DIALOG_OPTION_BITONAL = "Bitonal"
ADJUST_IMAGES_DIALOG_BUTTON_OK = "OK"
ADJUST_IMAGES_DIALOG_BUTTON_CANCEL = "Cancel"
ADJUST_IMAGES_DIALOG_BUTTON_APPLY = "Apply"
ADJUST_IMAGES_DIALOG_TITLE_SAVE_FAILED = "Save Failed"
ADJUST_IMAGES_DIALOG_MESSAGE_FAILED_TO_SAVE_IMAGE_ADJUSTMENTS = (
    "Failed to save image adjustments."
)
# Dialogs, module dialogs.ai_changeset_review_dialog
AI_CHANGESET_REVIEW_DIALOG_PLACEHOLDER_VALUE = "Value"
AI_CHANGESET_REVIEW_DIALOG_SUMMARY_SET_PAGE_SCALE = (
    "Set the page scale to {sf1:g} : {sf2:g} (was {previous_sf1:g} : {previous_sf2:g})."
)
AI_CHANGESET_REVIEW_DIALOG_SUMMARY_ADD_ONE_TAKEOFF_ONE_CONDITION = (
    "Add {takeoff_count} takeoff in {condition_count} new condition."
)
AI_CHANGESET_REVIEW_DIALOG_SUMMARY_ADD_TAKEOFFS_ONE_CONDITION = (
    "Add {takeoff_count} takeoffs in {condition_count} new condition."
)
AI_CHANGESET_REVIEW_DIALOG_SUMMARY_ADD_ONE_TAKEOFF_CONDITIONS = (
    "Add {takeoff_count} takeoff in {condition_count} new conditions."
)
AI_CHANGESET_REVIEW_DIALOG_SUMMARY_ADD_TAKEOFFS_CONDITIONS = (
    "Add {takeoff_count} takeoffs in {condition_count} new conditions."
)
AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_VALUE_IN_INCHES = (
    "Enter a valid value in inches."
)
AI_CHANGESET_REVIEW_DIALOG_MESSAGE_ENTER_A_VALID_NUMBER = "Enter a valid number."
# Dialogs, module dialogs.areas_dialog
AREAS_DIALOG_HEADER_AREA_NAME = "Area Name"
AREAS_DIALOG_BUTTON_NEW = "New"
AREAS_DIALOG_BUTTON_DELETE = "Delete"
AREAS_DIALOG_BUTTON_INDENT = "Indent >>"
AREAS_DIALOG_BUTTON_OUTDENT = "<< Outdent"
AREAS_DIALOG_BUTTON_MOVE_UP = "Move Up"
AREAS_DIALOG_BUTTON_MOVE_DOWN = "Move Down"
AREAS_DIALOG_BUTTON_OK = "OK"
AREAS_DIALOG_TITLE_DUPLICATE_AREA = "Duplicate Area"
AREAS_DIALOG_MESSAGE_AREA_ALREADY_EXISTS = "Area {name} already exists."
AREAS_DIALOG_TITLE_DELETE_BID_AREA = "Delete Bid Area"
AREAS_DIALOG_LABEL_SUB_AREAS = "sub-areas"
AREAS_DIALOG_BUTTON_SELECT = "Select"
AREAS_DIALOG_BUTTON_CANCEL = "Cancel"
AREAS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_AREA_USAGE = "Failed to validate area usage."
AREAS_DIALOG_MESSAGE_ENTER_A_NAME_FOR_THE_NEW_AREA = (
    "Enter a name for the new area before you move another area into it."
)
AREAS_DIALOG_TITLE_BID_AREAS = "Bid Areas"
# Dialogs, module dialogs.condition_types_dialog
CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES = "Condition Types"
CONDITION_TYPES_DIALOG_HEADER_CONDITION_TYPE = "Condition Type"
CONDITION_TYPES_DIALOG_TITLE_DELETE_CONDITION_TYPE = "Delete Condition Type"
CONDITION_TYPES_DIALOG_LABEL_FIND = "Find:"
CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE = "Duplicate Condition Type"
CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS = (
    "Condition type {name} already exists."
)
CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE = (
    "Failed to rename condition type."
)
CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE = (
    "Failed to create condition type."
)
CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE = (
    "Failed to delete condition type."
)
# Dialogs, module dialogs.cover_sheet.dialog
COVER_SHEET_DIALOG_ITEM_PAGE_SIZE = (
    '{name} ({short_side:.{precision}f}" x {long_side:.{precision}f}")'
)
COVER_SHEET_DIALOG_LABEL_COPY_OF = "Copy of {name}"
COVER_SHEET_DIALOG_TAB_PLAN_ORGANIZER = "Plan Organizer"
COVER_SHEET_DIALOG_TAB_PREFERENCES = "Preferences"
COVER_SHEET_DIALOG_LABEL_NOTES = "Notes:"
COVER_SHEET_DIALOG_BUTTON_OK = "OK"
COVER_SHEET_DIALOG_BUTTON_CANCEL = "Cancel"
COVER_SHEET_DIALOG_BUTTON_AREAS = "Areas"
COVER_SHEET_DIALOG_HEADER_SHEET_NO = "Sheet No."
COVER_SHEET_DIALOG_HEADER_SHEET_NAME = "Sheet Name"
COVER_SHEET_DIALOG_HEADER_PAGE_SIZE = "Page Size"
COVER_SHEET_DIALOG_HEADER_SCALE = "Scale"
COVER_SHEET_DIALOG_HEADER_IMAGE_FILE = "Image File"
COVER_SHEET_DIALOG_HEADER_OVERLAY_IMAGE = "Overlay Image"
COVER_SHEET_DIALOG_HEADER_INDEX = "Index"
COVER_SHEET_DIALOG_HEADER_SHOW = "Show"
COVER_SHEET_DIALOG_GROUP_GENERAL = "General"
COVER_SHEET_DIALOG_OPTION_INCHES = "Inches"
COVER_SHEET_DIALOG_OPTION_MILLIMETERS = "Millimeters"
COVER_SHEET_DIALOG_LABEL_BASE_MEASUREMENT = "Base measurement:"
COVER_SHEET_DIALOG_LABEL_INCHES = "inches"
COVER_SHEET_DIALOG_LABEL_TAKEOFF_IN_INCREMENTS_OF = "Takeoff in increments of:"
COVER_SHEET_DIALOG_GROUP_NEW_PAGE_DEFAULTS = "New Page Defaults"
COVER_SHEET_DIALOG_LABEL_PAGE_SIZE = "Page size:"
COVER_SHEET_DIALOG_CHOICE_ARCHITECTURAL = "Architectural"
COVER_SHEET_DIALOG_CHOICE_CIVIL = "Civil"
COVER_SHEET_DIALOG_CHOICE_METRIC = "Metric"
COVER_SHEET_DIALOG_LABEL_SCALE_STYLE = "Scale style:"
COVER_SHEET_DIALOG_LABEL_SCALE = "Scale:"
COVER_SHEET_DIALOG_TOOLTIP_IMAGE_FILE_WAS_NOT_FOUND = (
    "The image file was not found:\n{path}"
)
COVER_SHEET_DIALOG_TOOLTIP_OVERLAY_IMAGE_WAS_NOT_FOUND = (
    "The overlay image was not found:\n{path}"
)
COVER_SHEET_DIALOG_TOOLTIP_CANNOT_BE_ACCESSED = "{reason}\n{path}"
COVER_SHEET_DIALOG_TITLE_SELECT_IMAGE_FILES = "Select Image Files"
COVER_SHEET_DIALOG_LABEL_MILLIMETERS = "millimeters"
COVER_SHEET_DIALOG_TITLE_SELECT_IMAGE = "Select Image"
COVER_SHEET_DIALOG_TITLE_COVER_SHEET = "Cover Sheet"
COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR = "Refresh Error"
COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED = (
    "The bid area changes were saved, but the area list could not be refreshed. "
    "Reopen the database to see the latest bid areas."
)
COVER_SHEET_DIALOG_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE = (
    "The job statuses could not be read again. A new job status may be missing from "
    "the list even though it was saved. Open the list again to check before you add "
    "it another time."
)
COVER_SHEET_DIALOG_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE = (
    "The employees could not be read again. A new employee may be missing from the "
    "list even though it was saved. Open the list again to check before you add it "
    "another time."
)
COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_JOB_STATUS_NO_LONGER_EXISTS = (
    "The chosen job status no longer exists. Check the job status before you click OK."
)
COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_EMPLOYEE_NO_LONGER_EXISTS = (
    "The chosen employee no longer exists. Check the estimator before you click OK."
)
COVER_SHEET_DIALOG_MESSAGE_THE_BID_NUMBER_MUST_BE = (
    "The bid number must be a whole number, zero or greater. Correct it and click OK "
    "again."
)
COVER_SHEET_DIALOG_MESSAGE_THE_TAKEOFF_INCREMENT_MUST_BE = (
    "The takeoff increment must be a number, zero or greater. Correct it and click OK "
    "again."
)
COVER_SHEET_DIALOG_TITLE_DELETE_VERIFICATION = "Delete Verification"
COVER_SHEET_DIALOG_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_NOT = (
    "Cannot delete {folder_name} because it is not empty.\n\nPlease remove all pages from "
    "a folder before attempting to delete it."
)
COVER_SHEET_DIALOG_MESSAGE_THE_COVER_SHEET_COULD_NOT_BE = (
    "The cover sheet could not be saved. Your changes are still in this dialog."
)
COVER_SHEET_DIALOG_MESSAGE_THE_EDIT_LOCK_WAS_LOST_SO = (
    "The edit lock was lost, so the cover sheet cannot be saved right now. "
    "Your changes are still in the cover sheet. Click OK there to try again."
)
COVER_SHEET_DIALOG_TITLE_BID_AREAS_UNAVAILABLE = "Bid Areas Unavailable"
COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREAS_COULD_NOT_BE = (
    "The bid areas could not be loaded. Close and reopen the database, then try again."
)
COVER_SHEET_DIALOG_TITLE_PAGES_MISSING = "Pages Missing"
COVER_SHEET_DIALOG_MESSAGE_SOME_PAGES_COULD_NOT_BE_READ = (
    "Some pages could not be read and are missing. All other pages were "
    "added.\n\n{files}"
)
COVER_SHEET_DIALOG_LABEL_MISSING_PAGES_OF_FILE = (
    "{file_name}: {missing_count} of {page_count} pages missing ({pages})"
)
# Dialogs, module dialogs.create_database_dialog
CREATE_DATABASE_DIALOG_TITLE_CREATE_A_DATABASE_FOR_ME = "Create a Database for Me"
CREATE_DATABASE_DIALOG_LABEL_CLICK_HERE_IF_YOU_WOULD_LIKE = (
    "Click here if you would like OST Visualizer to create a database for you.\nIt "
    "will be stored in the default location."
)
CREATE_DATABASE_DIALOG_BUTTON_CREATE_A_DATABASE_FOR_ME = "Create a Database for Me"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_TOOLTIP_DROP_RUN = (
    "In the 3D view, adds a block at the end of each segment that reaches above "
    "the top by the Add Length, or below the bottom when the Add Length is "
    "negative. Quantities do not change."
)
EDIT_CONDITION_DIALOG_TITLE_EDIT_CONDITION_PROPERTIES = "Edit Condition Properties"
EDIT_CONDITION_DIALOG_TAB_GENERAL = "General"
EDIT_CONDITION_DIALOG_TAB_ADVANCED = "Advanced"
EDIT_CONDITION_DIALOG_BUTTON_TOP = "Top"
EDIT_CONDITION_DIALOG_BUTTON_BOTTOM = "Bottom"
EDIT_CONDITION_DIALOG_BUTTON_PREVIOUS = "Previous"
EDIT_CONDITION_DIALOG_BUTTON_NEXT = "Next"
EDIT_CONDITION_DIALOG_BUTTON_OK = "OK"
EDIT_CONDITION_DIALOG_BUTTON_CANCEL = "Cancel"
EDIT_CONDITION_DIALOG_BUTTON_APPLY = "Apply"
EDIT_CONDITION_DIALOG_GROUP_DIMENSIONS = "Dimensions"
EDIT_CONDITION_DIALOG_GROUP_APPEARANCE = "Appearance"
EDIT_CONDITION_DIALOG_GROUP_RESULTS = "Results"
EDIT_CONDITION_DIALOG_GROUP_NOTES = "Notes"
EDIT_CONDITION_DIALOG_CHOICE_UNKNOWN = "Unknown ({condition_type})"
EDIT_CONDITION_DIALOG_CHOICE_UNKNOWN_QUANTITY = "Unknown ({calc_type})"
EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES = "Condition Types"
EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE = (
    "Failed to create condition type."
)
EDIT_CONDITION_DIALOG_TITLE_LAYER_NOT_FOUND = "Layer Not Found"
EDIT_CONDITION_DIALOG_MESSAGE_LAYER_WAS_NOT_FOUND = (
    'Layer "{layer_name}" was not found.'
)
EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES = "Unsaved Changes"
EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR = (
    "Do you want to save your changes?"
)
EDIT_CONDITION_DIALOG_LABEL_THICKNESS = "Thickness"
EDIT_CONDITION_DIALOG_LABEL_HEIGHT = "Height"
EDIT_CONDITION_DIALOG_LABEL_WIDTH = "Width"
EDIT_CONDITION_DIALOG_CHOICE_NONE = "(none)"
EDIT_CONDITION_DIALOG_GROUP_PROPERTIES = "Properties"
EDIT_CONDITION_DIALOG_OPTION_DISPLAY_NAME = "Display name"
EDIT_CONDITION_DIALOG_TITLE_AMBIGUOUS_CONDITION_TYPE = "Ambiguous Condition Type"
EDIT_CONDITION_DIALOG_MESSAGE_MATCHES_MORE_THAN_ONE_CONDITION_TYPE = (
    '"{type_name}" matches more than one condition type. Select the intended item '
    "from the list."
)
EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE = "Invalid Value"
EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_DIMENSION_FOR = (
    '"{entered_value}" is not a valid dimension for {label}.'
)
EDIT_CONDITION_DIALOG_TITLE_VALIDATION_ERROR = "Validation Error"
EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_A_POSITIVE = (
    "Condition number must be a positive whole number."
)
EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_BETWEEN_1 = (
    "Condition number must be between 1 and {max_condition_number}."
)
EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED = "Save Failed"
EDIT_CONDITION_DIALOG_GROUP_MEASUREMENT = "Measurement"
EDIT_CONDITION_DIALOG_OPTION_ROUND_QUANTITY = "Round quantity"
EDIT_CONDITION_DIALOG_OPTION_DROP_RUN = "Drop/Run"
EDIT_CONDITION_DIALOG_OPTION_TRIM = "Trim"
EDIT_CONDITION_DIALOG_OPTION_SET_AS_CURVED_SEGMENT = "Set as curved segment"
EDIT_CONDITION_DIALOG_OPTION_GRID = "Grid"
EDIT_CONDITION_DIALOG_OPTION_DISPLAY_PATTERN_WHILE_DRAWING = (
    "Display pattern while drawing"
)
EDIT_CONDITION_DIALOG_OPTION_DISPLAY_DIMENSION = "Display dimension"
EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_ELEVATION = (
    '"{elev_value}" is not a valid elevation. {hint}'
)
EDIT_CONDITION_DIALOG_LABEL_X = "x"
EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_NUMBER_FOR = (
    '"{ds_text}" is not a valid number for Display Size.'
)
EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_FINITE_NUMBER = (
    "Rise must be a finite number."
)
EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_FINITE_NUMBER = (
    "Run must be a finite number."
)
EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_NUMBER = "Rise must be a number."
EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_NUMBER = "Run must be a number."
# Dialogs, module dialogs.employee_detail_dialog
EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL = "Employee Detail"
EMPLOYEE_DETAIL_DIALOG_BUTTON_OK = "OK"
EMPLOYEE_DETAIL_DIALOG_BUTTON_CANCEL = "Cancel"
EMPLOYEE_DETAIL_DIALOG_BUTTON_PREVIOUS = "Previous"
EMPLOYEE_DETAIL_DIALOG_BUTTON_NEXT = "Next"
# Dialogs, module dialogs.employees_dialog
EMPLOYEES_DIALOG_TITLE_EMPLOYEES = "Employees"
EMPLOYEES_DIALOG_HEADER_EMP_NO = "Emp. No."
EMPLOYEES_DIALOG_HEADER_NAME = "Name"
EMPLOYEES_DIALOG_HEADER_HOME_PHONE = "Home Phone"
EMPLOYEES_DIALOG_HEADER_MOBILE_PHONE = "Mobile Phone"
EMPLOYEES_DIALOG_BUTTON_NEW = "New"
EMPLOYEES_DIALOG_BUTTON_CHANGE = "Change"
EMPLOYEES_DIALOG_BUTTON_DELETE = "Delete"
EMPLOYEES_DIALOG_TITLE_DELETE_EMPLOYEE = "Delete Employee"
EMPLOYEES_DIALOG_BUTTON_CANCEL = "Cancel"
EMPLOYEES_DIALOG_MESSAGE_FAILED_TO_CREATE_EMPLOYEE = "Failed to create employee."
EMPLOYEES_DIALOG_MESSAGE_FAILED_TO_VALIDATE_USAGE = "Failed to validate usage."
EMPLOYEES_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW = (
    "These records changed while saving. Review the current values and try again."
)
# Dialogs, module dialogs.job_statuses_dialog
JOB_STATUSES_DIALOG_HEADER_LOCK_PROJECT = "Lock Project"
JOB_STATUSES_DIALOG_HEADER_DESCRIPTION = "Description"
JOB_STATUSES_DIALOG_BUTTON_MOVE_UP = "Move Up"
JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN = "Move Down"
JOB_STATUSES_DIALOG_BUTTON_OK = "OK"
JOB_STATUSES_DIALOG_BUTTON_SELECT = "Select"
# Dialogs, module dialogs.layers_dialog
LAYERS_DIALOG_TITLE_LAYERS = "Layers"
LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ = "The layers could not be read."
LAYERS_DIALOG_HEADER_SHOW = "Show"
LAYERS_DIALOG_HEADER_LAYER = "Layer"
LAYERS_DIALOG_TITLE_DELETE_LAYER = "Delete Layer"
LAYERS_DIALOG_TITLE_DUPLICATE_LAYER = "Duplicate Layer"
LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS = "Layer {name} already exists."
CHANGED_NAME_MESSAGE_WAS_NOT_SAVED_BECAUSE_IS_NOW_NAMED = (
    '"{new}" was not saved because "{shown}" is now named "{stored}".'
)
LAYERS_DIALOG_TITLE_RENAME_LAYER = "Rename Layer"
LAYERS_DIALOG_TITLE_NEW_LAYER = "New Layer"
LAYERS_DIALOG_MESSAGE_FAILED_TO_CREATE_LAYER = "Failed to create layer."
LAYERS_DIALOG_MESSAGE_FAILED_TO_DELETE_LAYER = "Failed to delete layer."
LAYERS_DIALOG_TITLE_LAYER_VISIBILITY = "Layer Visibility"
LAYERS_DIALOG_MESSAGE_LAYER_IS_NO_LONGER_AVAILABLE = "Layer is no longer available."
LAYERS_DIALOG_TITLE_MOVE_LAYER = "Move Layer"
LAYERS_DIALOG_TITLE_LAYER_UPDATE = "Layer Update"
LAYERS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_LAYER_USAGE = "Failed to validate layer usage."
# Dialogs, module dialogs.license_dialog
LICENSE_DIALOG_TITLE_LICENSE_AUTHORIZATION = "License Authorization"
LICENSE_DIALOG_LABEL_LICENSE_OVERVIEW = "License overview"
LICENSE_DIALOG_LABEL_STATUS_UNKNOWN = "Status: Unknown"
LICENSE_DIALOG_LABEL_EXPIRES_N_A = "Expires: N/A"
LICENSE_DIALOG_LABEL_LICENSE_KEY = "License key:"
LICENSE_DIALOG_BUTTON_ACTIVATE = "Activate"
LICENSE_DIALOG_BUTTON_CLOSE = "Close"
LICENSE_DIALOG_LABEL_STATUS = "Status: {status_text}"
LICENSE_DIALOG_LABEL_EXPIRES = "Expires: {formatted}"
LICENSE_DIALOG_LABEL_PROCESSING = "Processing..."
LICENSE_DIALOG_TITLE_MISSING_LICENSE_KEY = "Missing License Key"
LICENSE_DIALOG_MESSAGE_PLEASE_ENTER_A_LICENSE_KEY = "Please enter a license key."
LICENSE_DIALOG_TITLE_DEACTIVATE_LICENSE = "Deactivate License"
LICENSE_DIALOG_MESSAGE_ARE_YOU_SURE_YOU_WANT_TO = (
    "Are you sure you want to deactivate the current license?"
)
LICENSE_DIALOG_TITLE_LICENSE_ACTIVATED = "License Activated"
LICENSE_DIALOG_MESSAGE_YOUR_LICENSE_HAS_BEEN_SUCCESSFULLY_ACTIVATED = (
    "Your license has been successfully activated."
)
LICENSE_DIALOG_TITLE_ACTIVATION_FAILED = "Activation Failed"
LICENSE_DIALOG_TITLE_LICENSE_DEACTIVATED = "License Deactivated"
LICENSE_DIALOG_MESSAGE_LICENSE_HAS_BEEN_DEACTIVATED = "License has been deactivated."
LICENSE_DIALOG_TITLE_DEACTIVATION_FAILED = "Deactivation Failed"
# Dialogs, module dialogs.new_database_type_dialog
NEW_DATABASE_TYPE_DIALOG_TITLE_NEW_DATABASE_TYPE = "New Database Type"
# Dialogs, module dialogs.open_files_dialog
OPEN_FILES_DIALOG_TITLE_OPEN_DATABASES = "Open Databases"
OPEN_FILES_DIALOG_HEADER_OPEN = "Open"
OPEN_FILES_DIALOG_HEADER_TYPE = "Type"
OPEN_FILES_DIALOG_HEADER_DATABASE = "Database"
OPEN_FILES_DIALOG_HEADER_LOCATION = "Location"
OPEN_FILES_DIALOG_HEADER_DATE_MODIFIED = "Date Modified"
OPEN_FILES_DIALOG_HEADER_SIZE = "Size"
OPEN_FILES_DIALOG_BUTTON_CLOSE = "Close"
OPEN_FILES_DIALOG_BUTTON_FIND = "Find..."
OPEN_FILES_DIALOG_BUTTON_REMOVE = "Remove"
OPEN_FILES_DIALOG_GROUP_DATABASE_ACTIONS = "Database Actions"
OPEN_FILES_DIALOG_BUTTON_COMPACT_REPAIR = "Compact/Repair"
OPEN_FILES_DIALOG_TITLE_SELECT_DATABASE_FILE = "Select Database File"
OPEN_FILES_DIALOG_TITLE_CONFIRM_REMOVAL = "Confirm Removal"
OPEN_FILES_DIALOG_TITLE_SQL_SERVER = "SQL Server"
OPEN_FILES_DIALOG_MESSAGE_SQL_SERVER_SUPPORT_IS_UNAVAILABLE_IN = (
    "SQL Server support is unavailable in this installation."
)
OPEN_FILES_DIALOG_TITLE_DATABASE_CONNECTION_UPDATED = "Database Connection Updated"
OPEN_FILES_DIALOG_MESSAGE_THE_SAVED_SQL_SERVER_CONNECTION_WAS = (
    "The saved SQL Server connection was updated."
)
OPEN_FILES_DIALOG_TITLE_FILE_ALREADY_ADDED = "File Already Added"
OPEN_FILES_DIALOG_MESSAGE_THIS_FILE_IS_ALREADY_IN_THE = (
    "This file is already in the list."
)
OPEN_FILES_DIALOG_MESSAGE_THE_SQL_SERVER_CONNECTION_COULD_NOT = (
    "The SQL Server connection could not be saved."
)
# Dialogs, module dialogs.options.dialog
OPTIONS_DIALOG_MESSAGE_FAILED_TO_RESET_SETTINGS_REOPEN_OPTIONS = (
    "Failed to reset settings. Reopen Options and try again."
)
OPTIONS_DIALOG_MESSAGE_FAILED_TO_APPLY_SETTINGS_REOPEN_OPTIONS = (
    "Failed to apply settings. Reopen Options and try again."
)
# Dialogs, module dialogs.options.font_dialog
FONT_DIALOG_TITLE_FONT = "Font"
FONT_DIALOG_BUTTON_OK = "OK"
FONT_DIALOG_BUTTON_CANCEL = "Cancel"
FONT_DIALOG_GROUP_SAMPLE = "Sample"
FONT_DIALOG_LABEL_FONT = "Font:"
FONT_DIALOG_LABEL_FONT_STYLE = "Font style:"
FONT_DIALOG_LABEL_SIZE = "Size:"
# Dialogs, module dialogs.options.fonts_colors_tab
FONTS_COLORS_TAB_GROUP_DEFAULT_FONT = "Default Font"
FONTS_COLORS_TAB_BUTTON_CHANGE_FONT = "Change Font..."
FONTS_COLORS_TAB_GROUP_DEFAULT_COLOR = "Default Color"
FONTS_COLORS_TAB_BUTTON_CHANGE_COLOR = "Change Color..."
FONTS_COLORS_TAB_LABEL_AABBYYZZ_PT = "AaBbYyZz\n{family}, {style_name}, {point_size} pt"
FONTS_COLORS_TAB_TITLE_COLOR = "Color"
# Dialogs, module dialogs.options.mcp_setup_tab
MCP_SETUP_TAB_LABEL_CONNECT_AI_TOOLS = "Connect AI tools"
MCP_SETUP_TAB_LABEL_COPY_ONE_SETUP_OPTION_BELOW_THEN = (
    "Copy one setup option below, then restart that AI tool."
)
MCP_SETUP_TAB_LABEL_CODEX_CONNECTS_TO_THE_LOCAL_STDIO = (
    "Codex connects to the local stdio helper and sees checked files or live "
    "context from OST Visualizer."
)
MCP_SETUP_TAB_LABEL_LETS_AN_AI_TOOL_READ_SHEETS = (
    "Lets an AI tool read sheets, drawing text, linework and quantities of the bid "
    "open in this window and propose slabs or a page scale. Nothing changes until "
    "you accept a proposal in this window. Drawing text is passed to the AI as "
    "data only."
)
MCP_SETUP_TAB_OPTION_ALLOW_AI_TAKEOFF_TOOLS_WHILE_OST = (
    "Allow AI takeoff tools while OST Visualizer is open"
)
# Dialogs, module dialogs.payroll_class_dialog
PAYROLL_CLASS_DIALOG_HEADER_PAYROLL_CLASS = "Payroll Class"
PAYROLL_CLASS_DIALOG_BUTTON_OK = "OK"
PAYROLL_CLASS_DIALOG_BUTTON_SELECT = "Select"
# Dialogs, module dialogs.rename_page_dialog
RENAME_PAGE_DIALOG_TITLE_RENAME_PAGE = "Rename Page"
RENAME_PAGE_DIALOG_BUTTON_OK = "OK"
RENAME_PAGE_DIALOG_BUTTON_CANCEL = "Cancel"
RENAME_PAGE_DIALOG_BUTTON_PREVIOUS_PAGE = "Previous Page"
RENAME_PAGE_DIALOG_BUTTON_NEXT_PAGE = "Next Page"
RENAME_PAGE_DIALOG_LABEL_OLD_NAME = "Old name:"
RENAME_PAGE_DIALOG_LABEL_NEW_NAME = "New name:"
RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR = "Validation Error"
RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_EMPTY = "Page name cannot be empty."
RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_LONGER_THAN = (
    "Page name cannot be longer than {max_length} characters."
)
RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED = "Save Failed"
RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE = "Failed to rename page."
# Dialogs, module dialogs.select_database_type_dialog
SELECT_DATABASE_TYPE_DIALOG_TITLE_SELECT_DATABASE_TYPE = "Select Database Type"
SELECT_DATABASE_TYPE_DIALOG_OPTION_MICROSOFT_ACCESS = "Microsoft Access"
SELECT_DATABASE_TYPE_DIALOG_OPTION_MICROSOFT_SQL_SERVER = "Microsoft SQL Server"
SELECT_DATABASE_TYPE_DIALOG_LABEL_SELECT_DATABASE_TYPE = "Select database type:"
# Dialogs, module dialogs.select_named_view_dialog
SELECT_NAMED_VIEW_DIALOG_TITLE_SELECT_NAMED_VIEW = "Select Named View"
SELECT_NAMED_VIEW_DIALOG_OPTION_TO_AN_EXISTING_NAMED_VIEW = "To an existing Named View"
SELECT_NAMED_VIEW_DIALOG_OPTION_CREATE_A_NEW_NAMED_VIEW = "Create a new Named View"
SELECT_NAMED_VIEW_DIALOG_LABEL_CONNECT_HOTLINK = "Connect Hotlink"
# Dialogs, module dialogs.set_scale_dialog
SET_SCALE_DIALOG_TITLE_SET_SCALE = "Set Scale"
SET_SCALE_DIALOG_LABEL_SCALE_STYLE = "Scale style:"
SET_SCALE_DIALOG_OPTION_PREDEFINED_SCALE = "Predefined scale"
SET_SCALE_DIALOG_OPTION_CUSTOM_SCALE = "Custom scale"
SET_SCALE_DIALOG_OPTION_APPLY_TO_ALL_PAGES = "Apply to all pages"
SET_SCALE_DIALOG_BUTTON_OK = "OK"
SET_SCALE_DIALOG_BUTTON_CANCEL = "Cancel"
SET_SCALE_DIALOG_BUTTON_APPLY = "Apply"
SET_SCALE_DIALOG_MESSAGE_CUSTOM_SCALE_VALUES_CANNOT_BE_EMPTY = (
    "Custom scale values cannot be empty."
)
SET_SCALE_DIALOG_MESSAGE_CUSTOM_SCALE_VALUES_MUST_BE_POSITIVE = (
    "Custom scale values must be positive."
)
SET_SCALE_DIALOG_TITLE_SAVE_FAILED = "Save Failed"
SET_SCALE_DIALOG_MESSAGE_FAILED_TO_SAVE_PAGE_SCALE = "Failed to save page scale."
SET_SCALE_DIALOG_MESSAGE_SELECT_A_PREDEFINED_SCALE = "Select a predefined scale."
SET_SCALE_DIALOG_MESSAGE_THE_SECOND_CUSTOM_SCALE_VALUE_IS_NOT = (
    'The second custom scale value "{entered_value}" is not a valid number.'
)
SET_SCALE_DIALOG_MESSAGE_THE_FIRST_CUSTOM_SCALE_VALUE_IS_NOT = (
    'The first custom scale value "{entered_value}" is not a valid number.'
)
# Dialogs, module dialogs.sql_connection_dialog
SQL_CONNECTION_DIALOG_PLACEHOLDER_LOCALHOST_SERVER_INSTANCE_OR_HOST_PORT = (
    "localhost, server\\instance, or host,port"
)
SQL_CONNECTION_DIALOG_LABEL_SQL_SERVER = "SQL Server:"
SQL_CONNECTION_DIALOG_OPTION_WINDOWS_AUTHENTICATION = "Windows authentication"
SQL_CONNECTION_DIALOG_OPTION_SQL_SERVER_AUTHENTICATION = "SQL Server authentication"
SQL_CONNECTION_DIALOG_LABEL_LOGIN_NAME = "Login name:"
SQL_CONNECTION_DIALOG_LABEL_LOGIN_CREDENTIAL = "Password:"
SQL_CONNECTION_DIALOG_OPTION_ENCRYPT_CONNECTION = "Encrypt connection"
SQL_CONNECTION_DIALOG_OPTION_TRUST_SERVER_CERTIFICATE = "Trust server certificate"
SQL_CONNECTION_DIALOG_TOOLTIP_CLEAR_THIS_TO_VALIDATE_THE_SERVER = (
    "Clear this to validate the server certificate and hostname. Keep encryption "
    "enabled for the deployment's validated TLS policy."
)
SQL_CONNECTION_DIALOG_BUTTON_CONNECT = "Connect"
SQL_CONNECTION_DIALOG_LABEL_CONNECT_USING = "Connect using:"
SQL_CONNECTION_DIALOG_TITLE_SQL_SERVER = "SQL Server"
SQL_CONNECTION_DIALOG_MESSAGE_ENTER_A_SQL_SERVER_NAME = "Enter a SQL Server name."
SQL_CONNECTION_DIALOG_LABEL_USE_A_SEPARATE_ACCOUNT_WITH_PERMISSION = (
    "Use a separate account with permission to create databases. These credentials "
    "are used only for setup."
)
SQL_CONNECTION_DIALOG_TITLE_SQL_SERVER_AUTHENTICATION = "SQL Server Authentication"
SQL_CONNECTION_DIALOG_MESSAGE_ENTER_BOTH_A_LOGIN_NAME_AND = (
    "Enter both a login name and password."
)
# Dialogs, module dialogs.sql_database_dialog
SQL_DATABASE_DIALOG_TITLE_DATABASE_PROPERTIES_SQL_SERVER = (
    "Database Properties (SQL Server)"
)
SQL_DATABASE_DIALOG_LABEL_DATABASE = "Database:"
SQL_DATABASE_DIALOG_TOOLTIP_THE_ACCOUNT_SELECTED_HERE_IS_USED = (
    "The account selected here is used for normal access. You will be asked for "
    "separate temporary database-creator credentials."
)
SQL_DATABASE_DIALOG_TITLE_SQL_SERVER = "SQL Server"
SQL_DATABASE_DIALOG_MESSAGE_SELECT_A_DATABASE = "Select a database."
SQL_DATABASE_DIALOG_MESSAGE_YOU_DO_NOT_HAVE_PERMISSION_TO = (
    "You do not have permission to create a database."
)
SQL_DATABASE_DIALOG_MESSAGE_DATABASE_SETUP_DID_NOT_COMPLETE_INSPECT = (
    "Database setup did not complete. Inspect the server before retrying creation."
)
# Dialogs, module dialogs.synchronization_conflict_dialog
SYNCHRONIZATION_CONFLICT_DIALOG_TITLE_SQL_EDIT_CONFLICT = "SQL Edit Conflict"
# Dialogs, module dialogs.update_dialog
UPDATE_DIALOG_TITLE_UPDATE_AVAILABLE = "Update Available"
UPDATE_DIALOG_LABEL_UPDATE_AVAILABLE = "Update Available"
UPDATE_DIALOG_LABEL_A_NEW_VERSION_OF_OST_VISUALIZER = (
    "A new version of OST Visualizer is available!\n\nYour version: "
    "{your_version}\nLatest version: {current_version}{release_date_text}\n\nWould "
    "you like to download the latest version now?"
)
UPDATE_DIALOG_BUTTON_YES_DOWNLOAD = "Yes, Download"
UPDATE_DIALOG_BUTTON_NO_LATER = "No, Later"
UPDATE_DIALOG_LABEL_CHANGELOG = "Changelog"
UPDATE_DIALOG_MESSAGE_NO_RELEASE_NOTES_ARE_AVAILABLE = (
    "No release notes are available for this version."
)
UPDATE_DIALOG_LABEL_VIEW_FULL_RELEASE_NOTES = (
    '<a href="{escape}">View full release notes</a>'
)
# Handlers, module handlers.condition_action_handler
CONDITION_ACTION_HANDLER_TITLE_REFRESH_ERROR = "Refresh Error"
CONDITION_ACTION_HANDLER_MESSAGE_THE_LAYER_WAS_CREATED_BUT_THE = (
    "The layer was created and added to the list, but the rest of the list could "
    "not be refreshed."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_WAS_CREATED_BUT_THE = (
    "The condition type was created and added to the list, but the rest of the "
    "list could not be refreshed."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED = (
    "The condition type changes were saved, but the condition type list could not "
    "be refreshed. Reopen the database to see the latest condition types."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DUPLICATED_BUT_THE_CONDITIONS = (
    "The condition was duplicated, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_MOVED_BUT_THE_CONDITIONS = (
    "The condition was moved, but the conditions list could not be refreshed. Reopen "
    "the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_CREATED_BUT_THE_CONDITIONS = (
    "The folder was created, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_RENAMED_BUT_THE = (
    "The folder was renamed, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_DELETED_BUT_THE = (
    "The folder was deleted, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDERS_WERE_DELETED_BUT_THE = (
    "The folders were deleted, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITION = (
    "Failed to delete the condition. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITIONS = (
    "Failed to delete the conditions. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DELETED_BUT_THE = (
    "The condition was deleted, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITIONS_WERE_DELETED_BUT_THE = (
    "The conditions were deleted, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_THE_CONDITION_FOLDER = (
    "Failed to create the condition folder. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_RENAME_THE_CONDITION_FOLDER = (
    "Failed to rename the condition folder. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITION_FOLDER = (
    "Failed to delete the condition folder. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_CONDITION_FOLDERS = (
    "Failed to delete {folder_count} condition folders. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_LABEL_NEW_FOLDER_NUMBERED = "New Folder ({number})"
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_UPDATED_BUT_THE_CONDITIONS = (
    "The condition was updated, but the conditions list could not be refreshed. "
    "Reopen the database to see the latest conditions."
)
CONDITION_ACTION_HANDLER_TITLE_DELETE_FOLDER = "Delete Folder"
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_CREATED_BUT_THE = (
    "The condition was created, but the conditions list could not be refreshed. "
    "Reopen the database to see the new condition."
)
CONDITION_ACTION_HANDLER_TITLE_RENUMBER_CONDITIONS = "Renumber Conditions"
CONDITION_ACTION_HANDLER_MESSAGE_RENUMBER_ALL_THE_CONDITIONS_USING_THE = (
    "Renumber all the conditions using the current sort order?\nThis cannot be undone."
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_RENUMBER_CONDITIONS = (
    "Failed to renumber conditions. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITIONS_WERE_RENUMBERED_BUT_THE = (
    "The conditions were renumbered, but the conditions list could not be "
    "refreshed. Reopen the database to see the new numbers."
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_THE_CONDITION = (
    "Failed to duplicate the condition. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_THE_CONDITIONS = (
    "Failed to duplicate the conditions. {db_locked_hint}"
)
CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_AND_REASSIGN_TAKEOFF = (
    "Duplicate and Reassign Takeoff"
)
CONDITION_ACTION_HANDLER_TITLE_PASTE_CONDITIONS = "Paste Conditions"
CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_CONDITIONS = "Duplicate Conditions"
# Handlers, module handlers.cover_sheet_handler
COVER_SHEET_HANDLER_TITLE_ADD_PAGE = "Add Page"
COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_ADD_PAGE = "Failed to add page. {db_locked_hint}"
COVER_SHEET_HANDLER_TITLE_COVER_SHEET = "Cover Sheet"
COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_JOB_STATUS = (
    "Failed to save job status. {db_locked_hint}"
)
COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_LOAD_COVER_SHEET_DATA = (
    "Failed to load cover sheet data. {db_locked_hint}"
)
COVER_SHEET_HANDLER_MESSAGE_THE_PAGES_COULD_NOT_BE_READ = "The pages could not be read."
COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS = (
    "Failed to verify page contents. {db_locked_hint}"
)
COVER_SHEET_HANDLER_MESSAGE_DO_YOU_WANT_TO_ADD_A = "Do you want to add a new page?"
COVER_SHEET_HANDLER_TITLE_NEW_PROJECT = "New Project"
COVER_SHEET_HANDLER_TITLE_BID_AREAS = "Bid Areas"
COVER_SHEET_HANDLER_MESSAGE_THE_BID_IS_LOCKED_BY_ITS_JOB_STATUS = (
    "The bid is locked by its job status. These changes were not saved: {fields}. "
    "To save them, choose a job status that does not lock the bid."
)
COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_COVER_SHEET_DATA = (
    "Failed to save cover sheet data. {db_locked_hint}"
)
# Handlers, module handlers.export_handler
EXPORT_HANDLER_LABEL_PAGES_PDF = "{bid_name} - {page_count} Pages.pdf"
EXPORT_HANDLER_LABEL_BID_AND_PAGE = "{bid_name} - {page_name}"
EXPORT_HANDLER_TITLE_EXPORT_CANCELLED = "Export Cancelled"
EXPORT_HANDLER_MESSAGE_AFTER_DROPPING_ELEVATIONS_CONDITION_NAME_BECAME_IDENTICAL = (
    "\n\nNote: after dropping elevations, 1 condition name became identical "
    "({shown}). Each condition was still exported as its own entry; none were merged."
)
EXPORT_HANDLER_MESSAGE_AFTER_DROPPING_ELEVATIONS_CONDITION_NAMES_BECAME_IDENTICAL = (
    "\n\nNote: after dropping elevations, {collision_count} condition names became "
    "identical ({shown}). Each condition was still exported as its own entry; none "
    "were merged."
)
EXPORT_HANDLER_TEXT_NAMES_AND_MORE = "{shown} and {hidden_count} more"
EXPORT_HANDLER_MESSAGE_THE_SELECTED_BID_OR_PAGE_CHANGED = (
    "The selected bid or page changed while the save dialog was open. Please start "
    "the export again."
)
EXPORT_HANDLER_FILE_FILTER_PDF_FILES_PDF_ALL_FILES = (
    "PDF Files (*.pdf);;All Files (*.*)"
)
EXPORT_HANDLER_TITLE_EXPORT_SUMMARY_AS_CSV = "Export Summary as CSV"
EXPORT_HANDLER_FILE_FILTER_CSV_FILES_CSV_ALL_FILES = (
    "CSV Files (*.csv);;All Files (*.*)"
)
EXPORT_HANDLER_TITLE_REPLACE_FILE = "Replace File"
EXPORT_HANDLER_MESSAGE_ALREADY_EXISTS_DO_YOU_WANT_TO = (
    "{filename} already exists. Do you want to replace it?"
)
EXPORT_HANDLER_TITLE_EXPORT_ERROR = "Export Error"
EXPORT_HANDLER_FILE_FILTER_FILES_ALL_FILES = (
    "{format_name} Files (*.{extension});;All Files (*.*)"
)
EXPORT_HANDLER_MESSAGE_A_SELECTED_PAGE_CHANGED_BEFORE_THE = (
    "A selected page changed before the save dialog opened. Please start the "
    "export again."
)
EXPORT_HANDLER_TITLE_NO_VALID_PAGES = "No Valid Pages"
EXPORT_HANDLER_MESSAGE_NO_VALID_PAGES_SELECTED_FOR_EXPORT = (
    "No valid pages selected for export."
)
EXPORT_HANDLER_TITLE_INVALID_SAVE_LOCATION = "Invalid Save Location"
EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE = (
    "Cannot save over a selected base or overlay source file.\nPlease choose a "
    "different filename or location."
)
EXPORT_HANDLER_TITLE_EXPORT_COMPLETE = "Export Complete"
EXPORT_HANDLER_TITLE_NO_DATA = "No Data"
EXPORT_HANDLER_TITLE_OVERLAY_LEFT_OUT = "Overlay Left Out"
EXPORT_HANDLER_TITLE_DRAWING_LEFT_OUT = "Drawing Left Out"
EXPORT_HANDLER_MESSAGE_THE_DRAWING_OF_PAGE_IS_NOT_IN_THE_HTML_FILE = (
    "The drawing of page {page_name} is not in the HTML file, so the page shows its "
    "takeoffs on a blank sheet. Only PDF drawings that can be opened are put in the "
    "file."
)
EXPORT_HANDLER_MESSAGE_THE_DRAWINGS_OF_PAGES_ARE_NOT_IN_THE_HTML_FILE = (
    "The drawings of these pages are not in the HTML file, so the pages show their "
    "takeoffs on a blank sheet: {page_names}. Only PDF drawings that can be opened "
    "are put in the file."
)
EXPORT_HANDLER_TITLE_NO_BID_SELECTED = "No Bid Selected"
EXPORT_HANDLER_MESSAGE_PLEASE_LOAD_A_DATABASE_AND_SELECT = (
    "Please load a database and select a bid before exporting."
)
EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_ONE_PAGE_TO = (
    "Successfully exported {page_count} page to {filename}"
)
EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGES_TO = (
    "Successfully exported {page_count} pages to {filename}"
)
EXPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT_OF = (
    "An unexpected error stopped the export of the {format_name} file. Please try "
    "again or choose a different destination; if the problem continues, contact "
    "support."
)
# Handlers, module handlers.file_operation_handler
FILE_OPERATION_HANDLER_TITLE_SQL_DATABASE_NOT_READY = "SQL Database Not Ready"
FILE_OPERATION_HANDLER_TITLE_RECONNECT_SQL_SERVER_DATABASE = (
    "Reconnect SQL Server Database"
)
FILE_OPERATION_HANDLER_TITLE_DATABASE_OPERATION_PENDING = "Database Operation Pending"
FILE_OPERATION_HANDLER_MESSAGE_WAIT_FOR_THE_CURRENT_DATABASE_OPERATION = (
    "Wait for the current database operation to finish before changing Open Files "
    "again."
)
FILE_OPERATION_HANDLER_TITLE_SQL_SERVER = "SQL Server"
FILE_OPERATION_HANDLER_MESSAGE_SQL_SERVER_SUPPORT_IS_UNAVAILABLE_IN = (
    "SQL Server support is unavailable in this installation."
)
FILE_OPERATION_HANDLER_MESSAGE_THIS_SQL_SERVER_DATABASE_IS_ALREADY = (
    "This SQL Server database is already in Open Files."
)
FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_AND_CONNECTION_WERE_SAVED = (
    "The database and connection were saved, but opening could not start. "
    "Reconnect through Open Files. The server database was retained."
)
FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE = "Unload File"
FILE_OPERATION_HANDLER_TITLE_NO_FILE_LOADED = "No File Loaded"
FILE_OPERATION_HANDLER_MESSAGE_THERE_IS_NO_FILE_CURRENTLY_LOADED = (
    "There is no file currently loaded."
)
FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR = "Compact/Repair"
FILE_OPERATION_HANDLER_MESSAGE_CLOSE_OTHER_EDITORS_BEFORE_DATABASE_MAINTENANCE = (
    "Close other editors before database maintenance. Unsaved drafts will not be "
    "discarded."
)
FILE_OPERATION_HANDLER_MESSAGE_COMPACT_AND_REPAIR_THE_SELECTED_DATABASE = (
    "Compact and repair the selected database? Close this database in other "
    "applications first. It will be unavailable during maintenance and reloaded "
    "afterward."
)
FILE_OPERATION_HANDLER_TITLE_OPEN_FILES = "Open Files"
FILE_OPERATION_HANDLER_MESSAGE_THE_CHECKED_SQL_STATE_COULD_NOT = (
    "The checked SQL state could not be preserved while critical writes drain, so "
    "no databases were unloaded."
)
FILE_OPERATION_HANDLER_MESSAGE_FAILED_TO_UNLOAD = "Failed to unload {raw}."
FILE_OPERATION_HANDLER_TITLE_ERROR_LOADING_FILE = "Error Loading File"
FILE_OPERATION_HANDLER_MESSAGE_FAILED_TO_LOAD = (
    "Failed to load {display_name}:\n{reason}"
)
FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SUBMITTED_BEFORE_RECONNECTING = (
    "A critical database setting could not be submitted before reconnecting."
)
FILE_OPERATION_HANDLER_TITLE_REMOVE_SQL_SERVER_CONNECTION = (
    "Remove SQL Server Connection"
)
FILE_OPERATION_HANDLER_MESSAGE_THE_SAVED_DATABASE_ENTRY_WAS_REMOVED = (
    "The saved database entry was removed, but its Windows credential could not be "
    "deleted."
)
FILE_OPERATION_HANDLER_MESSAGE_THE_FINAL_CHECKED_DATABASE_STATE_COULD = (
    "The final checked database state could not be saved after applying Open Files "
    "changes."
)
FILE_OPERATION_HANDLER_MESSAGE_OPEN_FILES_STATE_NOT_SAVED_DATABASE_NOT_UNLOADED = (
    "The Open Files state could not be saved, so the database was not unloaded."
)
FILE_OPERATION_HANDLER_MESSAGE_OPEN_FILES_STATE_NOT_SAVED_NO_DATABASE_CHANGES = (
    "The Open Files state could not be saved, so no database changes were applied."
)
FILE_OPERATION_HANDLER_MESSAGE_SOME_TEMPORARY_FILES_COULD_NOT_BE_REMOVED = (
    "Some temporary files from database maintenance could not be removed."
)
FILE_OPERATION_HANDLER_MESSAGE_A_DATABASE_COULD_NOT_BE_LOADED = (
    "A database could not be loaded and its checked state could not be cleared."
)
FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_COULD_NOT_BE_UNLOADED = (
    "The database could not be unloaded and its saved Open Files state could not "
    "be restored."
)
FILE_OPERATION_HANDLER_MESSAGE_SQL_CREDENTIALS_NOT_FINALIZED_NO_DATABASE_CHANGES = (
    "The SQL credentials could not be finalized, so no database changes were applied."
)
FILE_OPERATION_HANDLER_MESSAGE_SQL_CREDENTIALS_NOT_FINALIZED_STATE_NOT_RESTORED = (
    "The SQL credentials could not be finalized and the previous Open Files state "
    "could not be restored."
)
# Handlers, module handlers.import_handler
IMPORT_HANDLER_TITLE_IMPORT_FILE = "Import {format_name} File"
IMPORT_HANDLER_FILE_FILTER_FILES = "{format_name} Files (*.{extension})"
IMPORT_HANDLER_TITLE_IMPORT_ERROR = "Import Error"
IMPORT_HANDLER_TITLE_NO_DATABASE = "No Database"
IMPORT_HANDLER_MESSAGE_NO_DATABASE_IS_LOADED_PLEASE_OPEN = (
    "No database is loaded. Please open a database file before importing."
)
IMPORT_HANDLER_TITLE_IMPORT_CANCELLED = "Import Cancelled"
IMPORT_HANDLER_MESSAGE_THE_SELECTED_IMPORT_DESTINATION_IS_NO = (
    "The selected import destination is no longer available. Select the database "
    "or project again."
)
IMPORT_HANDLER_MESSAGE_THE_SELECTED_DATABASE_OR_PROJECT_CHANGED = (
    "The selected database or project changed while the file dialog was open. "
    "Select the destination again before importing."
)
IMPORT_HANDLER_TITLE_IMPORT_COMPLETE = "Import Complete"
IMPORT_HANDLER_MESSAGE_SUCCESSFULLY_IMPORTED_INTO_THE_DATABASE = (
    'Successfully imported "{filename}" into the database.'
)
IMPORT_HANDLER_TITLE_IMPORT_STATUS_UNKNOWN = "Import Status Unknown"
IMPORT_HANDLER_MESSAGE_THE_COMMIT_STATUS_FOR_IS_BEING = (
    'The commit status for "{filename}" is being recovered. Do not import the file '
    "again until recovery completes."
)
IMPORT_HANDLER_MESSAGE_THE_FILE_IS_DAMAGED_OR_USES = (
    "The {format_name} file is damaged or uses an unsupported format, so it cannot be "
    "imported."
)
IMPORT_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_IMPORT = (
    "An unexpected error stopped the import of the {format_name} file. Please check "
    "that the file is valid and try again; if the problem continues, contact support."
)
IMPORT_HANDLER_MESSAGE_THE_IMPORT_COULD_NOT_BE_QUEUED = (
    "The {format_name} import could not be queued."
)
IMPORT_HANDLER_TITLE_REFRESH_ERROR = "Refresh Error"
IMPORT_HANDLER_MESSAGE_SUCCESSFULLY_IMPORTED_BUT_THE_DATABASE_VIEW = (
    'Successfully imported "{filename}", but the database view could not be '
    "refreshed. Reopen the database to see the imported project."
)
# Handlers, module handlers.plan_view_action_handler
PLAN_VIEW_ACTION_HANDLER_MESSAGE_ONE_TAKEOFF_WAS_NOT_PLACED = (
    "1 takeoff was not placed."
)
PLAN_VIEW_ACTION_HANDLER_MESSAGE_TAKEOFFS_WERE_NOT_PLACED = (
    "{takeoff_count} takeoffs were not placed."
)
PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_HOTLINK_WAS_NOT_PLACED = (
    "The hotlink was not placed because the page was reloaded."
)
ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_ANNOTATION_WAS_PUT_ON_THE_LAYER = (
    '1 annotation was put on the layer "{layer_name}" because its own layer no longer '
    "exists."
)
ANNOTATION_WRITE_COORDINATOR_MESSAGE_ANNOTATIONS_WERE_PUT_ON_THE_LAYER = (
    '{annotation_count} annotations were put on the layer "{layer_name}" because '
    "their own layers no longer exist."
)
ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_ANNOTATION_WAS_RESTORED_WITHOUT_A_LAYER = (
    "1 annotation was restored without a layer because its own layer no longer exists."
)
ANNOTATION_WRITE_COORDINATOR_MESSAGE_ANNOTATIONS_WERE_RESTORED_WITHOUT_A_LAYER = (
    "{annotation_count} annotations were restored without a layer because their own "
    "layers no longer exist."
)
ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_PERCENT_ENTRY_WAS_NOT_RESTORED = (
    "1 percent complete entry was not restored because its labor activity, or other "
    "data it belongs to, was deleted."
)
ANNOTATION_WRITE_COORDINATOR_MESSAGE_PERCENT_ENTRIES_WERE_NOT_RESTORED = (
    "{entry_count} percent complete entries were not restored because their labor "
    "activity, or other data they belong to, was deleted."
)
PLAN_VIEW_ACTION_HANDLER_TITLE_DATABASE_WRITE = "Database Write"
PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_ANNOTATIONS_COULD_NOT_BE_SAVED = (
    "The annotations could not be saved. Reload the bid and verify its page and layer "
    "settings before trying again."
)
PLAN_VIEW_ACTION_HANDLER_TITLE_PASTE = "Paste"
PLAN_VIEW_ACTION_HANDLER_TITLE_DELETE_NAMED_VIEW = "Delete Named View"
# Handlers, module handlers.project_write_handler
PROJECT_WRITE_HANDLER_TITLE_PASTE_ERROR = "Paste Error"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_PASTE_BID = (
    "Failed to paste bid. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_ERROR = "Duplicate Error"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_BID = (
    "Failed to duplicate bid. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_TITLE_RENAME_ERROR = "Rename Error"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_RENAME_PROJECT = (
    "Failed to rename project. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_TITLE_JOB_STATUS = "Job Status"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_CHANGE_JOB_STATUS = (
    "Failed to change job status. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_TITLE_PASTE_PARTIALLY_COMPLETED = "Paste Partially Completed"
PROJECT_WRITE_HANDLER_TITLE_CANNOT_DELETE_PROJECT = "Cannot Delete Project"
PROJECT_WRITE_HANDLER_MESSAGE_SOME_SELECTED_PROJECTS_STILL_HAVE_BIDS = (
    "Some selected projects still have bids inside.\nOnly empty projects can be "
    "deleted."
)
PROJECT_WRITE_HANDLER_TITLE_DELETE_PROJECTS = "Delete Projects"
PROJECT_WRITE_HANDLER_TITLE_DELETE_ERROR = "Delete Error"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DELETE_PROJECTS = (
    "Failed to delete projects. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR = "Refresh Error"
PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_DUPLICATED_BUT_THE = (
    "The bid was duplicated, but the project tree could not be refreshed. Reopen "
    "the database to see the duplicated bid."
)
PROJECT_WRITE_HANDLER_MESSAGE_ONE_NOTE_WAS_LEFT_OUT_OF_THE_COPY = (
    "1 note was left out of the copy because it is on a page that belongs to no "
    "bid. The original bid keeps it."
)
PROJECT_WRITE_HANDLER_MESSAGE_NOTES_WERE_LEFT_OUT_OF_THE_COPY = (
    "{note_count} notes were left out of the copy because they are on pages that "
    "belong to no bid. The original bid keeps them."
)
PROJECT_WRITE_HANDLER_TITLE_MOVE_ERROR = "Move Error"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_MOVE_BIDS = (
    "Failed to move bids. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_PASTED_BUT_THE = (
    "The bid was pasted, but the project tree could not be refreshed. Reopen the "
    "database to see the pasted bid."
)
PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE = (
    "The change was saved, but the project tree could not be refreshed. Reopen the "
    "database to see the change."
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_MOVED_THE_OTHER_BIDS_WERE_NOT = (
    "Bids moved: {stored_count} of {bid_count}. The other bids were not moved. "
    "{db_locked_hint}"
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_MOVED_REOPEN_THE_DATABASE = (
    "Bids moved: {stored_count} of {bid_count}. The other bids were not moved and "
    "the project tree could not be refreshed. Reopen the database to see the change."
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_DELETED_THE_OTHER_BIDS_WERE_NOT = (
    "Bids deleted: {stored_count} of {bid_count}. The other bids were not deleted. "
    "{db_locked_hint}"
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_DELETED_REOPEN_THE_DATABASE = (
    "Bids deleted: {stored_count} of {bid_count}. The other bids were not deleted "
    "and the project tree could not be refreshed. Reopen the database to see the "
    "change."
)
PROJECT_WRITE_HANDLER_TITLE_RESTORE_ERROR = "Restore Error"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_RESTORE_BIDS = (
    "Failed to restore bids. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_TITLE_DELETE_BIDS = "Delete Bids"
PROJECT_WRITE_HANDLER_TITLE_MOVE_TO_DELETED_BIDS = "Move to Deleted Bids"
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DELETE_BIDS = (
    "Failed to delete bids. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_DELETED_BUT_THE = (
    "The bid was deleted, but the project tree could not be refreshed. Reopen the "
    "database to see the change."
)
PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_MOVE_BIDS_TO_DELETED = (
    "Failed to move bids to Deleted Bids. {db_locked_hint}"
)
PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_MOVED_TO_DELETED = (
    "The bid was moved to Deleted Bids, but the project tree could not be "
    "refreshed. Reopen the database to see the change."
)
# Components, module components.condition_summary
CONDITION_SUMMARY_ACTION_COPY = "Copy"
CONDITION_SUMMARY_ACTION_DELETE = "Delete"
CONDITION_SUMMARY_ACTION_EXPAND_ALL = "Expand All"
CONDITION_SUMMARY_ACTION_COLLAPSE_ALL = "Collapse All"
# Components, module components.conditions_sidebar
CONDITIONS_SIDEBAR_HEADER_NO = "No."
CONDITIONS_SIDEBAR_HEADER_NAME = "Name"
CONDITIONS_SIDEBAR_HEADER_QTY_1 = "Qty 1"
CONDITIONS_SIDEBAR_HEADER_QTY_2 = "Qty 2"
CONDITIONS_SIDEBAR_HEADER_QTY_3 = "Qty 3"
CONDITIONS_SIDEBAR_TOOLTIP_NEW_FOLDER = "New folder"
CONDITIONS_SIDEBAR_MENU_NEW = "New"
CONDITIONS_SIDEBAR_TITLE_DUPLICATE_CONDITION = "Duplicate Condition"
CONDITIONS_SIDEBAR_MESSAGE_CONDITION_ALREADY_EXISTS = "Condition {name} already exists."
CONDITIONS_SIDEBAR_TITLE_DUPLICATE_FOLDER = "Duplicate Folder"
CONDITIONS_SIDEBAR_MESSAGE_FOLDER_ALREADY_EXISTS = "Folder {name} already exists."
# Components, module components.layers_sidebar
LAYERS_SIDEBAR_HEADER_SHOW = "Show"
LAYERS_SIDEBAR_HEADER_LAYER = "Layer"
LAYERS_SIDEBAR_TITLE_DELETE_LAYER = "Delete Layer"
# Panels whose list could not be read
READABLE_PANEL_MESSAGE_OPEN_IT_AGAIN = (
    "{message}\nClose this panel and open it again to try again."
)
CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ = (
    "The condition folders could not be read."
)
UI_EVENT_COORDINATOR_TITLE_OPEN_BID = "Open Bid"
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ = (
    "The layers could not be read. Hidden layers may be shown on the plan."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_AREAS_COULD_NOT_BE_READ = (
    "The areas could not be read. Drawing, pasting takeoffs and assigning areas are "
    "switched off. Open the bid again to read the areas again."
)
LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER = "Duplicate Layer"
LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS = "Layer {name} already exists."
# Components, module components.mesh_view
MESH_VIEW_ACTION_SET_AS_CURVED_SEGMENT = "Set as Curved Segment"
MESH_VIEW_ACTION_ASSIGN_TO_CURRENT_AREA = "Assign to Current Area"
MESH_VIEW_ACTION_COUNT_AS_NEGATIVE_QUANTITY = "Count as Negative Quantity"
# Managers, module managers.detached_page_view_manager
DETACHED_PAGE_VIEW_MANAGER_TITLE_SET_SCALE = "Set Scale"
DETACHED_PAGE_VIEW_MANAGER_MESSAGE_THE_PAGE_SCALE_COULD_NOT_BE = (
    "The page scale could not be saved, so the previous scale is kept."
)
# Components, module components.settings_bar
SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE = "Bid Areas Unavailable"
SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE = (
    "The bid areas could not be loaded. Close and reopen the database, then try again."
)
SETTINGS_BAR_CHOICE_CUSTOM_SCALE = "Custom scale"
SETTINGS_BAR_TOOLTIP_AREA = "Area"
SETTINGS_BAR_LABEL_AREA = "Area"
SETTINGS_BAR_TITLE_BID_AREAS = "Bid Areas"
SETTINGS_BAR_MESSAGE_THE_AREAS_WERE_SAVED_BUT_COULD = (
    "The areas were saved, but could not be refreshed. Reopen the bid to reload them."
)
# Components, module components.plan_view.components.input_handler
INPUT_HANDLER_ACTION_COPY = "Copy"
INPUT_HANDLER_ACTION_SET_AS_CURVED_SEGMENT = "Set as Curved Segment"
INPUT_HANDLER_ACTION_ASSIGN_TO_CURRENT_AREA = "Assign to Current Area"
INPUT_HANDLER_ACTION_COUNT_AS_NEGATIVE_QUANTITY = "Count as Negative Quantity"
INPUT_HANDLER_ACTION_ADD_CONTROL_POINT = "Add Control Point"
INPUT_HANDLER_ACTION_SUBTRACT_CONTROL_POINT = "Subtract Control Point"
# Components, module components.plan_view.view
PLAN_VIEW_VIEW_TOOLTIP_TEXT_COLOR = "Text color"
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_CANNOT_BE_ACCESSED = (
    "Page image/PDF cannot be accessed."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_CANNOT_BE_ACCESSED_FILE = (
    "Page image/PDF cannot be accessed: {filename}."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_NOT_FOUND = (
    "Page image/PDF was not found or could not be loaded."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_NOT_FOUND_FILE = (
    "Page image/PDF was not found or could not be loaded: {filename}."
)
PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_CANNOT_BE_ACCESSED = (
    "Overlay image cannot be accessed."
)
PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_CANNOT_BE_ACCESSED_FILE = (
    "Overlay image cannot be accessed: {filename}."
)
PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_NOT_FOUND = (
    "Overlay image was not found or could not be loaded."
)
PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_NOT_FOUND_FILE = (
    "Overlay image was not found or could not be loaded: {filename}."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_CANNOT_BE_ACCESSED = (
    "Page image/PDF or overlay image cannot be accessed."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_CANNOT_BE_ACCESSED_FILE = (
    "Page image/PDF or overlay image cannot be accessed: {filename}."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_NOT_FOUND = (
    "Page image/PDF or overlay image was not found or could not be loaded."
)
PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_NOT_FOUND_FILE = (
    "Page image/PDF or overlay image was not found or could not be loaded: {filename}."
)
PLAN_VIEW_VIEW_TOOLTIP_TEXT_COLOR_NAME = "Text color ({name})"
PLAN_VIEW_VIEW_TITLE_MOVE_OVERLAY_IMAGE = "Move Overlay Image"
PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_POSITION_COULD_NOT_BE = (
    "The overlay position could not be saved."
)
PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_POSITION_WAS_QUEUED_FOR = (
    "The overlay position was queued for saving, but the page could not be refreshed."
)
PLAN_VIEW_VIEW_TITLE_ALIGN_OVERLAY_IMAGE = "Align Overlay Image"
PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_COULD_NOT_BE_SAVED = (
    "The overlay alignment could not be saved."
)
PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_WAS_QUEUED_FOR = (
    "The overlay alignment was queued for saving, but the page could not be refreshed."
)
PLAN_VIEW_ALIGN_STEP_OVERLAY_POINT = "Click point {number} on the overlay (blue)."
PLAN_VIEW_ALIGN_STEP_DRAWING_POINT = (
    "Click the same point {number} on the drawing (red)."
)
PLAN_VIEW_ALIGN_STEP_READY = (
    "Press Enter to apply, or click point {number} on the overlay for a closer fit."
)
PLAN_VIEW_ALIGN_STEP_ALL_POINTS = "Press Enter to apply the alignment."
PLAN_VIEW_ALIGN_HINT = "Backspace removes the last point. Escape cancels."
PLAN_VIEW_ALIGN_AVERAGE_ERROR = "Average error: {length}"
PLAN_VIEW_ALIGN_AVERAGE_ERROR_BELOW_A_SIXTEENTH = 'Average error: less than 1/16"'
PLAN_VIEW_ALIGN_MESSAGE_CLICK_A_POINT_ON_THE_OVERLAY = (
    "Click a point on the overlay and the same point on the drawing before you "
    "apply the alignment."
)
PLAN_VIEW_ALIGN_MESSAGE_USE_UP_TO_THREE_PAIRS_OF_POINTS = (
    "Use up to three pairs of points."
)
PLAN_VIEW_ALIGN_MESSAGE_THE_POINT_COULD_NOT_BE_READ = (
    "The point could not be read. Click it again."
)
PLAN_VIEW_ALIGN_MESSAGE_THIS_PAGE_HAS_NO_OVERLAY_IMAGE = (
    "This page has no overlay image that can be aligned."
)
PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING = (
    "That point is outside the drawing. Click a point on the page."
)
PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_OVERLAY = (
    "That point is outside the overlay image. Click a point on the overlay."
)
PLAN_VIEW_ALIGN_MESSAGE_POINTS_TOO_CLOSE = (
    "The points are too close together. Click points that are farther apart."
)
PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_LINE = (
    "The three points are almost in a line. Click points near three different corners."
)
PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_DIFFERENT_ORDER = (
    "The points are in a different order on the overlay and the drawing. Click "
    "them in the same order."
)
PLAN_VIEW_ALIGN_MESSAGE_THESE_POINTS_WOULD_STRETCH_THE_OVERLAY = (
    "These points would stretch the overlay image too much. Check that each pair "
    "marks the same spot."
)
# Components, module components.progress_dialog
PROGRESS_DIALOG_TITLE_WORKING = "Working..."
PROGRESS_DIALOG_LABEL_PROCESSING = "Processing: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_EXPORTING = "Exporting: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_COMPACTING_REPAIRING = "Compacting/repairing: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_OPENING_SQL_DATABASE = "Opening SQL database: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_DUPLICATING = "Duplicating: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_PASTING = "Pasting: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_IMPORTING = "Importing: <b>{name}</b>..."
PROGRESS_DIALOG_LABEL_DATABASE_SETUP = "Database setup: <b>{name}</b>..."
PROGRESS_DIALOG_NAME_NEW_DATABASE = "New database"
# Components, module components.project_tree_view
PROJECT_TREE_VIEW_ACTION_RENAME = "Rename"
PROJECT_TREE_VIEW_ACTION_RENUMBER_CONDITIONS = "Renumber Conditions"
PROJECT_TREE_VIEW_ACTION_EMPTY_DELETED_BIDS_FOLDER = "Empty Deleted Bids Folder"
PROJECT_TREE_VIEW_ACTION_GROUP_BY_JOB_STATUS = "Group by Job Status"
PROJECT_TREE_VIEW_ACTION_EXPAND_ALL = "Expand All"
PROJECT_TREE_VIEW_ACTION_COLLAPSE_ALL = "Collapse All"
PROJECT_TREE_VIEW_MENU_NEW = "New"
PROJECT_TREE_VIEW_MENU_IMPORT = "Import"
PROJECT_TREE_VIEW_MENU_EXPORT = "Export"
PROJECT_TREE_VIEW_MENU_CHANGE_JOB_STATUS = "Change Job Status"
PROJECT_TREE_VIEW_ITEM_NO_PROJECTS_AVAILABLE = "No projects available"
PROJECT_TREE_VIEW_MESSAGE_NO_PROJECTS_MATCH_THE_FILTERS = (
    "No projects match the filters."
)
PROJECT_TREE_VIEW_STATUS_SHOWN_OF_ONE_PROJECT = "{shown} of 1 project"
PROJECT_TREE_VIEW_STATUS_SHOWN_OF_TOTAL_PROJECTS = "{shown} of {total} projects"
# Components, module components.project_filter_bar
PROJECT_FILTER_BAR_LABEL_PROJECT_NAME = "Project Name"
PROJECT_FILTER_BAR_LABEL_ESTIMATOR = "Estimator"
PROJECT_FILTER_BAR_LABEL_JOB_NO = "Job No."
PROJECT_FILTER_BAR_LABEL_JOB_STATUS = "Job Status"
PROJECT_FILTER_BAR_LABEL_ALL_ESTIMATORS = "(All Estimators)"
PROJECT_FILTER_BAR_LABEL_ALL_JOB_STATUSES = "(All Job Statuses)"
PROJECT_FILTER_BAR_LABEL_CLEAR_PROJECT_NAME = "Clear Project Name"
PROJECT_FILTER_BAR_LABEL_CLEAR_JOB_NO = "Clear Job No."
PROJECT_FILTER_BAR_TOOLTIP_PROJECT_NAME = (
    "Show projects whose name or project folder contains this text."
)
PROJECT_FILTER_BAR_TOOLTIP_ESTIMATOR = "Show the projects of one estimator."
PROJECT_FILTER_BAR_TOOLTIP_JOB_NO = "Show projects whose job number contains this text."
PROJECT_FILTER_BAR_TOOLTIP_JOB_STATUS = "Show the projects with one job status."
PROJECT_FILTER_BAR_TOOLTIP_CLEAR = "Clear the box."
PROJECT_TREE_VIEW_ACTION_COPY = "Copy"
PROJECT_TREE_VIEW_ACTION_PASTE = "Paste"
# Components, module components.toolbar_overflow
TOOLBAR_OVERFLOW_LABEL_SCALE = "Scale"
TOOLBAR_OVERFLOW_LABEL_AREA = "Area"
# Utils, module utils.combo_identity
COMBO_IDENTITY_MESSAGE_MATCHES_MORE_THAN_ONE_ITEM = (
    '"{entered_name}" matches more than one item. Select the intended item from '
    "the list."
)
# Utils, module utils.annotation_style_controls
ANNOTATION_STYLE_CONTROLS_ACTION_SELECT_COLOR = "Select Color..."
ANNOTATION_STYLE_CONTROLS_TOOLTIP_FONT_FAMILY = "Font family"
ANNOTATION_STYLE_CONTROLS_MENU_FONT_SIZE = "Font Size"
ANNOTATION_STYLE_CONTROLS_ACTION_BOLD = "Bold"
ANNOTATION_STYLE_CONTROLS_ACTION_ITALIC = "Italic"
ANNOTATION_STYLE_CONTROLS_ACTION_UNDERLINE = "Underline"
ANNOTATION_STYLE_CONTROLS_TOOLTIP_DEFAULT_ANNOTATION_STYLE = "Default annotation style"
ANNOTATION_STYLE_CONTROLS_ACTION_PX = "{width} px"
ANNOTATION_STYLE_CONTROLS_MENU_ALIGNMENT = "Alignment"
# Utils, module utils.dialog
UTILS_DIALOG_BUTTON_NEW = "New"
UTILS_DIALOG_BUTTON_DELETE = "Delete"
UTILS_DIALOG_LABEL_FIND = "Find:"
UTILS_DIALOG_BUTTON_CANCEL = "Cancel"
UTILS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_USAGE = "Failed to validate usage."
UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW = (
    "These records changed while saving. Review the current values and try again."
)
# Utils, module utils.messagebox
MESSAGEBOX_LOG_NOT_SHOWN_THE_APPLICATION_IS_SHUTTING_DOWN = (
    "(not shown: the application is shutting down)"
)
MESSAGEBOX_LOG_THE_EXCEPTION_TEXT_BELOW = "(the exception text below)"
# Utils, module utils.qt_log_handler
QT_LOG_HANDLER_LOG_QT_COULD_NOT_PAINT_ON_AN_EMPTY_IMAGE = (
    "Qt could not paint on an empty image ({message}) while painting from "
    "{frame}; {repeats} more since the last report were not logged."
)
QT_LOG_HANDLER_LOG_NO_APPLICATION_FRAME = "Qt code (no application frame on the stack)"
MESSAGEBOX_TITLE_DELETE_VERIFICATION = "Delete Verification"
MESSAGEBOX_TITLE_DELETE = 'Delete "{name}"?'
MESSAGEBOX_MESSAGE_DELETING_THIS_CONDITION_WILL_DELETE_ALL = (
    "Deleting this condition will delete all its takeoffs on all pages within this "
    "bid.\n\nThis cannot be undone.\n\nAre you sure you want to delete this "
    "condition?"
)
MESSAGEBOX_MESSAGE_YOU_ARE_DELETING_CONDITIONS = (
    "You are deleting {condition_count} conditions. Deleting a condition will "
    "delete all its takeoffs on all pages within this bid.\n\nThis cannot be "
    "undone.\n\nAre you sure you want to delete this condition?"
)
MESSAGEBOX_BUTTON_YES_TO_ALL = "Yes to All"
MESSAGEBOX_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_IN_USE = (
    'Cannot delete "{name}" because it is in use.'
)
MESSAGEBOX_MESSAGE_DELETE_ONE_ITEM = "Delete {item_count} item?"
MESSAGEBOX_MESSAGE_DELETE_ITEMS = "Delete {item_count} items?"
# Utils, module utils.named_view_validation
NAMED_VIEW_VALIDATION_TITLE_NAMED_VIEW = "Named View"
# Utils, module utils.overlay_context_menu
OVERLAY_CONTEXT_MENU_TITLE_SELECT_OVERLAY_IMAGE = "Select Overlay Image"
# Utils, module utils.view_context_menu
VIEW_CONTEXT_MENU_MENU_REASSIGN_CONDITION = "Reassign Condition"
VIEW_CONTEXT_MENU_MENU_LINE_WIDTH = "Line Width"
VIEW_CONTEXT_MENU_ACTION_PX = "{width} px"
VIEW_CONTEXT_MENU_ACTION_SELECT_COLOR = "Select Color..."
# Utils, module utils.window_title
WINDOW_TITLE_TITLE_DATABASE = "{database_name} - {app_title}"
WINDOW_TITLE_TITLE_BID_AND_DATABASE = "{bid_label}; {database_name} - {app_title}"
# Builders, module builders.component_builder
COMPONENT_BUILDER_TAB_PROJECTS = "Projects"
COMPONENT_BUILDER_ACTION_BACKOUT_MODE = "Backout Mode"
COMPONENT_BUILDER_ACTION_PROJECT = "Project"
COMPONENT_BUILDER_TOOLTIP_NEW_PROJECT = "New project"
COMPONENT_BUILDER_ACTION_FOLDER = "Folder"
COMPONENT_BUILDER_TOOLTIP_NEW_FOLDER = "New folder"
COMPONENT_BUILDER_ACTION_DATABASE = "Database"
COMPONENT_BUILDER_TOOLTIP_NEW_DATABASE = "New database"
COMPONENT_BUILDER_LABEL_NEW = "New"
COMPONENT_BUILDER_ACTION_OPEN = "Open..."
COMPONENT_BUILDER_TOOLTIP_OPEN = "Open"
COMPONENT_BUILDER_ACTION_COPY = "Copy"
COMPONENT_BUILDER_TOOLTIP_COPY = "Copy"
COMPONENT_BUILDER_ACTION_CUT = "Cut"
COMPONENT_BUILDER_TOOLTIP_CUT = "Cut"
COMPONENT_BUILDER_ACTION_PASTE = "Paste"
COMPONENT_BUILDER_TOOLTIP_PASTE = "Paste"
COMPONENT_BUILDER_ACTION_DUPLICATE = "Duplicate"
COMPONENT_BUILDER_TOOLTIP_DUPLICATE = "Duplicate"
COMPONENT_BUILDER_ACTION_DELETE = "Delete"
COMPONENT_BUILDER_TOOLTIP_DELETE = "Delete"
COMPONENT_BUILDER_ACTION_UNDO = "Undo"
COMPONENT_BUILDER_TOOLTIP_UNDO = "Undo"
COMPONENT_BUILDER_ACTION_REDO = "Redo"
COMPONENT_BUILDER_TOOLTIP_REDO = "Redo"
COMPONENT_BUILDER_LABEL_COVER_SHEET = "Cover Sheet"
COMPONENT_BUILDER_TOOLTIP_SHOW_COVER_SHEET = "Show cover sheet"
COMPONENT_BUILDER_ACTION_LAYERS_SIDEBAR = "Layers Sidebar"
COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_LAYERS_SIDEBAR = "Hide/show layers sidebar"
COMPONENT_BUILDER_ACTION_CONDITIONS_SIDEBAR = "Conditions Sidebar"
COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_CONDITIONS_SIDEBAR = "Hide/show conditions sidebar"
COMPONENT_BUILDER_ACTION_PAN_SIDEBAR = "Pan Sidebar"
COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR = "Hide/show pan sidebar"
COMPONENT_BUILDER_ACCESSIBLE_PAN_SIDEBAR = "Pan Sidebar"
COMPONENT_BUILDER_TAB_TAKEOFF = "Takeoff"
COMPONENT_BUILDER_TAB_SUMMARY = "Summary"
# Coordinators, module coordinators.ui_event_coordinator
UI_EVENT_COORDINATOR_TITLE_SQL_SYNCHRONIZATION = "SQL Synchronization"
UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR = "Refresh Error"
UI_EVENT_COORDINATOR_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED = (
    "The bid area changes were saved, but the area list could not be refreshed. "
    "Reopen the database to see the latest bid areas."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT = (
    "The employee changes were saved, but the employee list could not be "
    "refreshed. Reopen the database to see the latest employees."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED = (
    "The job status changes were saved, but the job status list could not be "
    "refreshed. Reopen the database to see the latest job statuses."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_PAYROLL_CLASS_CHANGES_WERE_SAVED = (
    "The payroll class changes were saved, but the payroll class list could not be "
    "refreshed. Reopen the database to see the latest payroll classes."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ = (
    "The condition types could not be read."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_WAS_CREATED_BUT_THE = (
    "The condition type was created and added to the list, but the rest of the "
    "list could not be refreshed."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED = (
    "The condition type changes were saved, but the condition type list could not "
    "be refreshed. Reopen the database to see the latest condition types."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_DEFAULT_LAYER_WAS_CREATED_BUT = (
    "The default layer was created and added to the list, but the rest of the "
    "list could not be refreshed."
)
UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE = "Delete Page"
UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS = (
    "Failed to verify page contents. {db_locked_hint}"
)
UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_PAGE = (
    "Failed to delete page. {db_locked_hint}"
)
UI_EVENT_COORDINATOR_MESSAGE_CANNOT_DELETE_THE_LAST_PAGE_IN = (
    "Cannot delete the last page in the bid."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_CHANGE_WAS_SAVED_BUT_THE = (
    "The page change was saved, but the page could not be refreshed. Reopen the "
    "database to see the change."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_WAS_DELETED_BUT_THE = (
    "The page was deleted, but the page list could not be refreshed. Reopen the "
    "database to see the change."
)
UI_EVENT_COORDINATOR_LOG_STALE_SQL_WRITE_WAS_DROPPED = (
    "Stale SQL write of %s:%s was dropped; the change feed catches up: %s"
)
UI_EVENT_COORDINATOR_MESSAGE_A_PAGE_OR_LAYER_CHANGE_COULD_NOT_BE = (
    "A page or layer change could not be saved."
)
UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED = (
    "Your change to {item} was not applied because it was changed in another "
    "session first. The newer version is shown now."
)
UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED_VERSION_NOT_CONFIRMED = (
    "Your change to {item} was not applied because its current version could "
    "not be confirmed. The newer version is shown now."
)
UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_APPLIED_BECAUSE_IT_USES = (
    "Your change was not applied because {item} it uses was changed in another "
    "session first. The newer version is shown now."
)
UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_APPLIED_BECAUSE_DELETED = (
    "Your change was not applied because {item} it uses was deleted in another session."
)

UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_AN_EARLIER = (
    "Your change was not saved because an earlier change conflicted with a change "
    "made in another session."
)
UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_EARLIER_COULD_NOT_BE = (
    "Your change was not saved because an earlier change could not be saved."
)
UI_EVENT_COORDINATOR_LABEL_THIS_ITEM = "this item"
UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF = "a takeoff"
UI_EVENT_COORDINATOR_LABEL_AN_ANNOTATION = "an annotation"
UI_EVENT_COORDINATOR_LABEL_A_CONDITION = "a condition"
UI_EVENT_COORDINATOR_LABEL_A_CONDITION_FOLDER = "a condition folder"
UI_EVENT_COORDINATOR_LABEL_A_PAGE = "a page"
UI_EVENT_COORDINATOR_LABEL_A_LAYER = "a layer"
UI_EVENT_COORDINATOR_LABEL_THE_PAGE = 'the page "{name}"'
UI_EVENT_COORDINATOR_LABEL_THE_LAYER = 'the layer "{name}"'
UI_EVENT_COORDINATOR_LABEL_THE_LAYER_ORDER = "the layer order"
UI_EVENT_COORDINATOR_LABEL_THE_DEFAULT_LAYERS = "the default layers"
UI_EVENT_COORDINATOR_LABEL_AN_AREA = "an area"
UI_EVENT_COORDINATOR_LABEL_THE_COVER_SHEET = "the cover sheet"
UI_EVENT_COORDINATOR_LABEL_THE_BID = "the bid"
UI_EVENT_COORDINATOR_LABEL_A_PROJECT = "a project"
UI_EVENT_COORDINATOR_LABEL_A_JOB_STATUS = "a job status"
UI_EVENT_COORDINATOR_LABEL_AN_EMPLOYEE = "an employee"
UI_EVENT_COORDINATOR_LABEL_A_PAYROLL_CLASS = "a payroll class"
UI_EVENT_COORDINATOR_LABEL_A_CONDITION_TYPE = "a condition type"

UI_EVENT_COORDINATOR_TITLE_OVERLAY_SELECTION_CANCELLED = "Overlay Selection Cancelled"
UI_EVENT_COORDINATOR_MESSAGE_THE_SELECTED_PAGE_CHANGED_WHILE_THE = (
    "The selected page changed while the file dialog was open. Please choose the "
    "overlay again."
)
UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER = "Delete Layer"
UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_LAYER = (
    "Failed to delete layer. {db_locked_hint}"
)
UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_LAYERS = (
    "Failed to delete {layer_count} layers. No layer was deleted. {db_locked_hint}"
)
UI_EVENT_COORDINATOR_TITLE_BID_AREAS = "Bid Areas"
UI_EVENT_COORDINATOR_TITLE_CONDITION_TYPES = "Condition Types"
UI_EVENT_COORDINATOR_TITLE_OPEN_SQL_BID = "Open SQL Bid"
UI_EVENT_COORDINATOR_TITLE_RENAME_PAGE = "Rename Page"
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_CREATED_BUT_THE = (
    "The layer was created and added to the list, but the rest of the list could "
    "not be refreshed."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE = (
    "The layer was renamed, but the layer list could not be refreshed. Reopen the "
    "database to see the change."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE = (
    "The layer was moved, but the layer list could not be refreshed. Reopen the "
    "database to see the change."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_DELETED_BUT_THE = (
    "The layer was deleted, but the layer list could not be refreshed. Reopen the "
    "database to see the change."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYERS_WERE_DELETED_BUT_THE = (
    "The layers were deleted, but the layer list could not be refreshed. Reopen the "
    "database to see the change."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_USAGE_COULD_NOT_BE_CHECKED = (
    "The layer usage could not be checked, so the layer was not deleted."
)
UI_EVENT_COORDINATOR_TITLE_LAYER_VISIBILITY = "Layer Visibility"
UI_EVENT_COORDINATOR_MESSAGE_THIS_BID_HAS_NO_LAYERS_OF_ITS = (
    "This bid has no layers of its own to show or hide."
)
UI_EVENT_COORDINATOR_MESSAGE_THIS_LAYER_IS_A_LOCKED_TEMPLATE = (
    "This layer is a locked template layer that other bids share, so it cannot be "
    "shown or hidden from this bid."
)
# Controllers, module controllers.menu_controller
MENU_CONTROLLER_LABEL_NEW_PROJECT_NUMBERED = "New Project {bid_number}"
MENU_CONTROLLER_LABEL_PAGE_1 = "Page 1"
MENU_CONTROLLER_TITLE_SELECT_OBJECTS_IN_CURRENT_AREA = "Select Objects in Current Area"
MENU_CONTROLLER_MESSAGE_THE_ACTIVE_PLAN_VIEW_IS_NO = (
    "The active plan view is no longer available. Activate an open plan view and "
    "try again."
)
MENU_CONTROLLER_TITLE_REFRESH_ERROR = "Refresh Error"
MENU_CONTROLLER_MESSAGE_THE_PROJECT_WAS_CREATED_BUT_THE = (
    "The project was created, but the project tree could not be refreshed. Reopen "
    "the database to see the created project."
)
MENU_CONTROLLER_TITLE_NEW_PROJECT = "New Project"
MENU_CONTROLLER_MESSAGE_THE_SETTINGS_COULD_NOT_BE_READ = (
    "The settings of the database could not be read."
)
MENU_CONTROLLER_MESSAGE_FAILED_TO_CREATE_PROJECT = (
    "Failed to create project. {db_locked_hint}"
)
MENU_CONTROLLER_TITLE_NEW_DATABASE = "New Database"
MENU_CONTROLLER_LABEL_DATABASE_NAME = "Database name:"
MENU_CONTROLLER_MESSAGE_THE_BID_WAS_CREATED_BUT_THE = (
    "The bid was created, but the project tree could not be refreshed. Reopen the "
    "database to see the created bid."
)
MENU_CONTROLLER_MESSAGE_FAILED_TO_CREATE_BID = "Failed to create bid."
# Services, module services.ai_undo_refusal_notice
AI_UNDO_REFUSAL_NOTICE_MESSAGE_COULD_NOT_BE_UNDONE = (
    "{action_label} could not be undone.\n\n{reason}"
)
# Windows, module windows.components.window
COMPONENTS_WINDOW_TITLE_OPEN_PAGE = "Open Page"
COMPONENTS_WINDOW_MESSAGE_THE_PAGE_COULD_NOT_BE_SHOWN = (
    "The page could not be shown. Select it again, or close this view and open it "
    "again."
)
COMPONENTS_WINDOW_TITLE_NAMED_VIEW = "Named View"
COMPONENTS_WINDOW_MESSAGE_THE_NAMED_VIEW_COULD_NOT_BE = (
    "The Named View could not be shown. The page is shown without zooming to it."
)
COMPONENTS_WINDOW_TITLE_DELETE_NAMED_VIEW = "Delete Named View"
# Main window.py: main_window
MAIN_WINDOW_ACTION_SELECT_ALL = "Select All"
MAIN_WINDOW_ACTION_STATUS_BAR = "Status Bar"
MAIN_WINDOW_TITLE_IMPORT_COMPLETE = "Import Complete"
MAIN_WINDOW_TITLE_ERROR = "Error"
MAIN_WINDOW_MESSAGE_FAILED_TO_CREATE_THE_DATABASE = (
    "Failed to create the database. Please try again; if the problem continues, "
    "contact support."
)
MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE = "Shutdown Incomplete"
MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED = (
    "Changes are still being saved to the database, so OST Visualizer stayed "
    "open. Try closing again in a moment."
)
WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET = "Changes Not Saved Yet"
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING = (
    "1 change is waiting to be saved because the connection to the database "
    "was lost.\n\nWait keeps OST Visualizer open and saves it when the "
    "connection comes back. Close Anyway closes now and the change is not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING = (
    "{count} changes are waiting to be saved because the connection to the "
    "database was lost.\n\nWait keeps OST Visualizer open and saves them when "
    "the connection comes back. Close Anyway closes now and the changes are not "
    "saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING_BECAUSE_THE_DATABASE = (
    "1 change is waiting to be saved because the database must be reloaded "
    "first.\n\nReload keeps OST Visualizer open, reloads the database and then "
    "saves the change. Close Anyway closes now and the change is not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BECAUSE_THE_DATABASE = (
    "{count} changes are waiting to be saved because the database must be "
    "reloaded first.\n\nReload keeps OST Visualizer open, reloads the database "
    "and then saves the changes. Close Anyway closes now and the changes are not "
    "saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING_BEING_RELOADED = (
    "1 change is waiting to be saved because the database is being reloaded."
    "\n\nWait keeps OST Visualizer open and saves it when the reload has finished. "
    "Close Anyway closes now and the change is not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BEING_RELOADED = (
    "{count} changes are waiting to be saved because the database is being reloaded."
    "\n\nWait keeps OST Visualizer open and saves them when the reload has finished. "
    "Close Anyway closes now and the changes are not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_THE_CHANGES_THAT_WERE_WAITING_COULD = (
    "The changes that were waiting could not be saved.\n\nCancel keeps OST "
    "Visualizer open. Close Anyway closes now."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_SETTING_COULD_NOT_BE_SAVED = (
    "1 setting could not be saved. The file or database may not be available."
    "\n\nCancel keeps OST Visualizer open. Close Anyway closes now and the setting "
    "is not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_SETTINGS_COULD_NOT_BE_SAVED = (
    "{count} settings could not be saved. The file or database may not be available."
    "\n\nCancel keeps OST Visualizer open. Close Anyway closes now and the settings "
    "are not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_SETTING_OF_NAME_COULD_NOT = (
    "1 setting of {name} could not be saved. The file or database may not be available."
    "\n\nCancel keeps it open. Unload Anyway unloads it now and the setting is not "
    "saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_SETTINGS_OF_NAME_COULD_NOT = (
    "{count} settings of {name} could not be saved. The file or database may not be "
    "available."
    "\n\nCancel keeps it open. Unload Anyway unloads it now and the settings are not "
    "saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_OF_NAME_IS_WAITING = (
    "1 change of {name} is waiting to be saved because the database must be "
    "reloaded first.\n\nReload keeps it open, reloads the database and then saves "
    "the change. Unload Anyway unloads it now and the change is not saved."
)
WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_OF_NAME_ARE_WAITING = (
    "{count} changes of {name} are waiting to be saved because the database must be "
    "reloaded first.\n\nReload keeps it open, reloads the database and then saves "
    "the changes. Unload Anyway unloads it now and the changes are not saved."
)
WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT = "Wait"
WAITING_CHANGES_CLOSE_GUARD_BUTTON_RELOAD = "Reload"
WAITING_CHANGES_CLOSE_GUARD_BUTTON_CANCEL = "Cancel"
WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY = "Close Anyway"
WAITING_CHANGES_CLOSE_GUARD_BUTTON_UNLOAD_ANYWAY = "Unload Anyway"
WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED = (
    "Closing with %d changes not saved: the connection to the database was lost"
)
WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION = (
    "Close cancelled: %d changes wait for the connection to the database"
)
WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_THE_DATABASE_WAS_NOT = (
    "Closing with %d changes not saved: the database was not reloaded"
)
WAITING_CHANGES_CLOSE_GUARD_LOG_UNLOADING_WITH_CHANGES_NOT_SAVED = (
    "Unloading with %d changes not saved: the database was not reloaded"
)
WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_A_RELOAD = (
    "Close cancelled: %d changes wait for a reload of the database"
)
WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET = (
    "Closing with %d changes not saved yet: a save is still running"
)
WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK = (
    "The connection to the database came back while closing; the waiting "
    "changes are saved before the application closes"
)
MAIN_WINDOW_TITLE_SQL_COLLABORATION = "SQL Collaboration"

MAIN_WINDOW_MESSAGE_OST_VISUALIZER_WILL_CLOSE_NOW_SQL = (
    "{reason}\n\nOST Visualizer will close now. SQL Server releases this session "
    "and its edit locks automatically within about a minute."
)
MAIN_WINDOW_TITLE_IMPORT_ERROR = "Import Error"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_SAVE_CONDITION = "Failed to save condition."
# Dialogs, module dialogs.license_dialog
LICENSE_DIALOG_MESSAGE_FAILED_TO_ACTIVATE_LICENSE = "Failed to activate license."
LICENSE_DIALOG_MESSAGE_FAILED_TO_DEACTIVATE_LICENSE = "Failed to deactivate license."
# Handlers, module handlers.condition_action_handler
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_CONDITION = (
    "Failed to create condition."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_EDIT_ACCESS = (
    "The active bid or edit access changed."
)
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_PENDING_VISUAL_STATE = (
    "Failed to save pending visual state."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_OPERATION_COULD_NOT_COMPLETE_RELOAD = (
    "The operation could not complete. Reload the database before retrying."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_COMMITTED_CONDITION_RESULT_WAS_INCOMPLETE = (
    "The committed condition result was incomplete."
)
CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_AUTHORITATIVE_CONDITION = (
    "The active bid or authoritative condition family changed."
)
# Handlers, module handlers.cover_sheet_handler
COVER_SHEET_HANDLER_MESSAGE_THE_UPDATE_FAILED = "The update failed."
# Handlers, module handlers.export_handler
EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_SUMMARY_TO = (
    "Successfully exported Summary to {filename}{elevation_collision_note}"
)
EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_BID_TO = (
    "Successfully exported bid to {filename}{elevation_collision_note}"
)
# Handlers, module handlers.file_operation_handler
FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_AND_ITS = (
    "The database was created and its connection saved, but it is not ready for "
    "editing. {detail} Reconnect through Open Files. The server database and saved "
    "runtime credentials were retained."
)
FILE_OPERATION_HANDLER_MESSAGE_THE_EXISTING_SQL_COLLABORATION_SESSION_COULD = (
    "The existing SQL collaboration session could not be closed safely."
)
FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_RECONNECTING = (
    "A critical database setting could not be saved before reconnecting."
)
FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_UNLOAD = (
    "A critical database setting could not be saved before unload."
)
FILE_OPERATION_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_UNLOAD = (
    "An unexpected error stopped the unload. The database is still open; please try "
    "again, and if the problem continues, contact support."
)
FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_BUT_ITS = (
    "The database was created, but its saved connection could not be stored. The "
    "server database was not deleted."
)
FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_BUT_ITS_CREDENTIAL = (
    "The database was created, but its saved connection could not be stored. The "
    "server database was not deleted. The temporary Windows credential could not be "
    "removed; remove it through Windows Credential Manager."
)
# Utils, module utils.messagebox
MESSAGEBOX_TITLE_NOT_FOUND = "Not Found"
MESSAGEBOX_MESSAGE_WAS_NOT_FOUND_WOULD_YOU_LIKE = (
    '"{name}" was not found.\n\nWould you like to add it?'
)
MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEM = (
    "{in_use_lines}\n\nDelete the other {item_count} item?"
)
MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEMS = (
    "{in_use_lines}\n\nDelete the other {item_count} items?"
)
# Coordinators, module coordinators.ui_event_coordinator
UI_EVENT_COORDINATOR_MESSAGE_THE_COMMITTED_UPDATE_REQUIRES_AUTHORITATIVE_SQL = (
    "The committed update requires authoritative SQL recovery."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_LEASE_COULD_NOT_BE = (
    "The edit lease could not be acquired."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_WAS_CANCELLED_WHILE_THE = (
    "The edit was cancelled while the view was closing."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_WAS_CANCELLED_BECAUSE_ITS = (
    "The edit was cancelled because its original context changed."
)
# Utils, module utils.lock_refusal
LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE = (
    "Your change was not saved because the connection to the database was interrupted."
)
LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED = "Your change was not saved. {reason}"
LOCK_REFUSAL_MESSAGE_THE_PAGE_SCALE_CANNOT_BE_USED = "The page scale cannot be used."
LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED = (
    "The newest changes had not arrived when this editor opened, so some values "
    "may be out of date."
)
# Utils, module utils.annotation_text_refusal
ANNOTATION_TEXT_REFUSAL_TITLE_ANNOTATION_TEXT = "Annotation Text"
ANNOTATION_TEXT_REFUSAL_TITLE_NOTES = "Notes"
ANNOTATION_TEXT_REFUSAL_MESSAGE_ANNOTATION_TEXT_CANNOT_BE_EMPTY = (
    "Annotation text cannot be empty."
)
ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_NOTES_WERE_NOT_SAVED = (
    "The notes were not saved because this database cannot store the character "
    '"{character}" ({code_point}). Remove or replace that character, then try again.'
)
ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_ANNOTATION_TEXT_WAS_NOT_SAVED = (
    "The annotation text was not saved because this database cannot store the "
    'character "{character}" ({code_point}). Remove or replace that character, '
    "then try again."
)
# Services, module services.modal_edit_lease_session

MODAL_EDIT_LEASE_SESSION_MESSAGE_THE_EDIT_WAS_CANCELLED_WHILE_THE = (
    "The edit was cancelled while the dialog was closing."
)
# Main window.py: main_window
MAIN_WINDOW_LOG_CLOSING_ANYWAY_NOT_EVERYTHING_WAS_SAVED = (
    "Closing anyway; not everything was saved: %s"
)
MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT = (
    "A critical database setting could not be saved before shutdown."
)
# Dialogs, module dialogs.cover_sheet.dialog
COVER_SHEET_DIALOG_TITLE_NEW_PROJECT = "New Project"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_PLACEHOLDER_E_G_3_2_M = "e.g. 3.2 m"
EDIT_CONDITION_DIALOG_PLACEHOLDER_E_G_10_6 = "e.g. 10' 6\""
# Dialogs, module dialogs.employees_dialog
EMPLOYEES_DIALOG_BUTTON_OK = "OK"
EMPLOYEES_DIALOG_BUTTON_SELECT = "Select"
EMPLOYEES_DIALOG_LABEL_BIDS = "bids"
# Dialogs, module dialogs.license_dialog
LICENSE_DIALOG_LABEL_DEACTIVATE = "Deactivate"
LICENSE_DIALOG_LABEL_ACTIVATE = "Activate"
# Dialogs, module dialogs.sql_connection_dialog
SQL_CONNECTION_DIALOG_TITLE_CONNECT_TO_SQL_SERVER_DATABASE_CREATOR = (
    "Connect to SQL Server - Database Creator"
)
SQL_CONNECTION_DIALOG_TITLE_CONNECT_TO_SQL_SERVER = "Connect to SQL Server"
# Dialogs, module dialogs.cover_sheet.dialog
# Dialogs, module dialogs.sql_database_dialog
SQL_DATABASE_DIALOG_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING = (
    "An unexpected error stopped opening the database. Please try again; if the "
    "problem continues, contact support."
)
SQL_DATABASE_DIALOG_MESSAGE_SETUP_FAILED_UNEXPECTEDLY = (
    "SQL database setup failed unexpectedly. Inspect the server before retrying; no "
    "connection was registered or database dropped."
)
SQL_DATABASE_DIALOG_MESSAGE_THE_SQL_SERVER_COULD_NOT_BE_REACHED = (
    "The SQL Server could not be reached. Check the server name and the network "
    "connection, then try again."
)
# Builders, module builders.component_builder
COMPONENT_BUILDER_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO = (
    "Select a visible area takeoff to create a backout."
)
# Components, module components.menu_builder
MENU_BUILDER_ACTION_TO_FILE = "To .{fmt} File"
MENU_BUILDER_ACTION_TO_CSV_FILE = "To .csv File"
MENU_BUILDER_ACTION_TO_PDF_FILE = "To .pdf File"
MENU_BUILDER_ACTION_TO_OST_FILE = "To .ost File"
MENU_BUILDER_ACTION_TO_OSP_FILE = "To .osp File"
MENU_BUILDER_MENU_NEW = "New"
MENU_BUILDER_ACTION_CLOSE = "Close"
MENU_BUILDER_MENU_IMPORT = "Import"
MENU_BUILDER_MENU_EXPORT = "Export"
MENU_BUILDER_ACTION_CHECK_AUTHORIZATION = "Check Authorization..."
MENU_BUILDER_ACTION_EXIT = "Exit"
MENU_BUILDER_ACTION_SELECT_OBJECTS_IN_CURRENT_AREA = "Select Objects in Current Area"
MENU_BUILDER_ACTION_SET_SCALE = "Set Scale..."
MENU_BUILDER_ACTION_RENAME_PAGE = "Rename Page..."
MENU_BUILDER_MENU_TOOLBARS = "Toolbars"
MENU_BUILDER_ACTION_RESET_LAYOUT = "Reset Layout"
MENU_BUILDER_MENU_TAKEOFF = "Takeoff"
MENU_BUILDER_MENU_TAKEOFF_TABS = "Takeoff Tabs"
MENU_BUILDER_MENU_THEME = "Theme"
MENU_BUILDER_ACTION_THEME_SYSTEM = "System"
MENU_BUILDER_ACTION_THEME_DARK = "Dark"
MENU_BUILDER_ACTION_THEME_LIGHT = "Light"
MENU_BUILDER_MENU_DARK_THEMES = "Dark Themes"
MENU_BUILDER_MENU_LIGHT_THEMES = "Light Themes"
MENU_BUILDER_ACTION_THEME_ATOM_ONE = "Atom One"
MENU_BUILDER_ACTION_THEME_BLENDER = "Blender"
MENU_BUILDER_ACTION_THEME_CATPPUCCIN_FRAPPE = "Catppuccin Frappe"
MENU_BUILDER_ACTION_THEME_CATPPUCCIN_LATTE = "Catppuccin Latte"
MENU_BUILDER_ACTION_THEME_CATPPUCCIN_MACCHIATO = "Catppuccin Macchiato"
MENU_BUILDER_ACTION_THEME_CATPPUCCIN_MOCHA = "Catppuccin Mocha"
MENU_BUILDER_ACTION_THEME_DRACULA = "Dracula"
MENU_BUILDER_ACTION_THEME_GITHUB_DARK = "GitHub Dark"
MENU_BUILDER_ACTION_THEME_GITHUB_LIGHT = "GitHub Light"
MENU_BUILDER_ACTION_THEME_MODERN_DARK = "Modern Dark"
MENU_BUILDER_ACTION_THEME_MODERN_LIGHT = "Modern Light"
MENU_BUILDER_ACTION_THEME_MONOKAI = "Monokai"
MENU_BUILDER_ACTION_THEME_NORD = "Nord"
MENU_BUILDER_ACTION_THEME_ONE_DARK_TWO = "One Dark Two"
MENU_BUILDER_ACTION_OPTIONS = "Options..."
MENU_BUILDER_ACTION_ADJUST_IMAGES = "Adjust Images"
MENU_BUILDER_ACTION_INVERT = "Invert"
MENU_BUILDER_ACTION_BITONAL = "Bitonal"
MENU_BUILDER_MENU_ROTATE_FLIP = "Rotate/Flip"
MENU_BUILDER_ACTION_REMOVE_OVERLAY_IMAGE = "Remove Overlay Image"
MENU_BUILDER_ACTION_SHOW_COVER_SHEET = "Show Cover Sheet"
MENU_BUILDER_ACTION_SHOW_AREAS = "Show Areas"
MENU_BUILDER_ACTION_RENUMBER_CONDITIONS = "Renumber Conditions"
MENU_BUILDER_ACTION_EMPLOYEES = "Employees"
MENU_BUILDER_ACTION_JOB_STATUSES = "Job Statuses"
MENU_BUILDER_ACTION_CONDITION_TYPES = "Condition Types"
MENU_BUILDER_ACTION_PAYROLL_CLASSES = "Payroll Classes"
MENU_BUILDER_ACTION_DEFAULT_LAYERS = "Default Layers"
MENU_BUILDER_ACTION_KEYBOARD_SHORTCUTS = "Keyboard Shortcuts..."
MENU_BUILDER_ACTION_ABOUT_OST_VISUALIZER = "About OST Visualizer..."
MENU_BUILDER_ACTION_OST_FILE = ".ost File..."
MENU_BUILDER_ACTION_OSP_FILE = ".osp File..."
MENU_BUILDER_ACTION_SYNC_2D_3D_DISPLAY_MODES = "Sync 2D/3D Display Modes"
MENU_BUILDER_MENU_3D_DISPLAY_MODE = "3D Display Mode"
MENU_BUILDER_MENU_2D_DISPLAY_MODE = "2D Display Mode"
MENU_BUILDER_ACTION_GRAYSCALE = "Grayscale"
MENU_BUILDER_ACTION_2D = "2D"
MENU_BUILDER_ACTION_3D = "3D"
MENU_BUILDER_ACTION_ROTATE_TAKEOFF_LEFT = "Rotate Takeoff Left"
MENU_BUILDER_ACTION_ROTATE_TAKEOFF_RIGHT = "Rotate Takeoff Right"
MENU_BUILDER_ACTION_FLIP_TAKEOFF_HORIZONTAL = "Flip Takeoff Horizontal"
MENU_BUILDER_ACTION_FLIP_TAKEOFF_VERTICAL = "Flip Takeoff Vertical"
MENU_BUILDER_ACTION_ROTATE_IMAGE_LEFT = "Rotate Image Left"
MENU_BUILDER_ACTION_ROTATE_IMAGE_RIGHT = "Rotate Image Right"
MENU_BUILDER_ACTION_FLIP_IMAGE_HORIZONTAL = "Flip Image Horizontal"
MENU_BUILDER_ACTION_FLIP_IMAGE_VERTICAL = "Flip Image Vertical"
MENU_BUILDER_ACTION_TRANSPARENT = "Transparent"
MENU_BUILDER_ACTION_SOLID = "Solid"
MENU_BUILDER_ACTION_ORIGINAL = "Original"
MENU_BUILDER_MENU_FILE = "File"
MENU_BUILDER_MENU_EDIT = "Edit"
MENU_BUILDER_MENU_VIEW = "View"
MENU_BUILDER_MENU_TOOLS = "Tools"
MENU_BUILDER_MENU_IMAGE = "Image"
MENU_BUILDER_MENU_PROJECT = "Project"
MENU_BUILDER_MENU_MASTER = "Master"
MENU_BUILDER_MENU_HELP = "Help"
# Components, module components.project_tree_view
PROJECT_TREE_VIEW_HEADER_NO = "No."
PROJECT_TREE_VIEW_HEADER_NAME = "Name"
PROJECT_TREE_VIEW_HEADER_STATUS = "Status"
PROJECT_TREE_VIEW_HEADER_BID_DATE = "Bid Date"
PROJECT_TREE_VIEW_HEADER_JOB_NO = "Job No."
PROJECT_TREE_VIEW_HEADER_ESTIMATOR = "Estimator"
PROJECT_TREE_VIEW_HEADER_PAGES = "Pages"
PROJECT_TREE_VIEW_HEADER_CONDITIONS = "Conditions"
PROJECT_TREE_VIEW_HEADER_NOTES = "Notes"
PROJECT_TREE_VIEW_HEADER_COPY_FROM = "Copy From"
PROJECT_TREE_VIEW_HEADER_COPY_TIMESTAMP = "Copy Timestamp"
PROJECT_TREE_VIEW_ACTION_RESTORE = "Restore"
PROJECT_TREE_VIEW_ACTION_RESTORE_BIDS = "Restore {bid_count} Bids"
# Components, module components.status_panel
STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_WAS_NOT_SAVED = (
    "{message} At least one other change was also not saved."
)
STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_IS_UNCERTAIN = (
    "{message} At least one other change was not saved or is uncertain."
)
STATUS_PANEL_STATUS_NOT_ACTIVATED = "NOT ACTIVATED"
STATUS_PANEL_STATUS_ACTIVATED = "ACTIVATED"
STATUS_PANEL_STATUS_SQL_CONNECTING = "SQL: CONNECTING"
STATUS_PANEL_STATUS_SQL_SYNCING = "SQL: SYNCING"
STATUS_PANEL_STATUS_SQL_CONNECTED = "SQL: CONNECTED"
STATUS_PANEL_STATUS_SQL_DISCONNECTED = "SQL: DISCONNECTED"
STATUS_PANEL_STATUS_SQL_SIGN_IN_REQUIRED = "SQL: SIGN IN REQUIRED"
STATUS_PANEL_STATUS_SQL_READ_ONLY = "SQL: READ ONLY"
STATUS_PANEL_STATUS_SQL_CONFLICT = "SQL: CONFLICT"
STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED = "SQL: RELOAD REQUIRED"
STATUS_PANEL_STATUS_SQL_BID_DAMAGED = "SQL: BID DAMAGED"
STATUS_PANEL_STATUS_SQL_RECOVERING = "SQL: RECOVERING"
STATUS_PANEL_STATUS_SQL_COMMITTED_SYNCING = "SQL: COMMITTED, SYNCING"
STATUS_PANEL_STATUS_SQL_SAVING = "SQL: SAVING"
STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN = "SQL: COMMIT UNKNOWN"
STATUS_PANEL_STATUS_WAITING_FOR_A_SAVE_TO_FINISH = "Waiting for a save to finish"
STATUS_PANEL_STATUS_SQL_ONE_CHANGE_WAITING = "{state}, 1 change waiting to be saved"
STATUS_PANEL_STATUS_SQL_CHANGES_WAITING = "{state}, {count} changes waiting to be saved"
STATUS_PANEL_STATUS_SQL_VIEWING_EDITING = (
    "SQL: {viewer_count} VIEWING / {editor_count} EDITING"
)
STATUS_PANEL_TOOLTIP_USER_VIEWING = "{user_name} (viewing, {application_version})"
STATUS_PANEL_TOOLTIP_USER_EDITING = "{user_name} (editing, {application_version})"
STATUS_PANEL_TOOLTIP_CLICK_TO_RELOAD_THE_DATABASE = (
    "{message}\nClick to reload the database."
)
STATUS_PANEL_TOOLTIP_CLICK_TO_HIDE_THIS_MESSAGE = "Click to hide this message."
# Coordinators, module coordinators.toolbar_state_coordinator
TOOLBAR_STATE_COORDINATOR_TOOLTIP_CREATE_A_BACKOUT_IN_THE_SELECTED = (
    "Create a backout in the selected area takeoff"
)
TOOLBAR_STATE_COORDINATOR_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO = (
    "Select a visible area takeoff to create a backout."
)
TOOLBAR_STATE_COORDINATOR_TOOLTIP_NOT_AVAILABLE_WHILE_A_CHANGE_IS_WAITING = (
    "{action}\nNot available while a change is waiting to be saved."
)
# Coordinators, module coordinators.ui_event_coordinator
UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING = (
    "The name you were typing was not saved."
)
UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED = (
    "The operation could not be completed."
)
# Dialogs, module dialogs.ai_changeset_review_dialog
AI_CHANGESET_REVIEW_DIALOG_TITLE_REVIEW_AI_CHANGESET = "Review AI Changeset"
# Dialogs, module dialogs.areas_dialog
AREAS_DIALOG_ITEM_EMPTY = "(empty)"
# Dialogs, module dialogs.cover_sheet.dialog
COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_INCHES = '{name} ({lh:.1f}" x {lw:.1f}")'
COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_METRIC = "{name} ({lh:.0f} x {lw:.0f})"
COVER_SHEET_DIALOG_NAME_FILES = "{total} files"
# Dialogs, module dialogs.cover_sheet.components
COVER_SHEET_COMPONENTS_LABEL_TIME_AM = "{hour}:{minute:02d} AM"
COVER_SHEET_COMPONENTS_LABEL_TIME_PM = "{hour}:{minute:02d} PM"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_TOOLTIP_CONDITION_STYLE_CANNOT_BE_CHANGED_AFTER = (
    "Condition style cannot be changed after takeoffs have been placed."
)
# Dialogs, module dialogs.layers_dialog
LAYERS_DIALOG_MESSAGE_FAILED_TO_RENAME_LAYER = "Failed to rename layer."
LAYERS_DIALOG_MESSAGE_LAYERS_WERE_DELETED_BUT_THE_REFRESH = (
    "Layers were deleted, but the refresh failed."
)
LAYERS_DIALOG_MESSAGE_FAILED_TO_UPDATE_LAYER_VISIBILITY = (
    "Failed to update layer visibility."
)
LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER = "Failed to move layer."
LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE = (
    "The layer was renamed, but the layer list could not be refreshed. Reopen the "
    "database to see the change."
)
LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE = (
    "The layer was moved, but the layer list could not be refreshed. Reopen the "
    "database to see the change."
)
# Dialogs, module dialogs.open_files_dialog
OPEN_FILES_DIALOG_FILE_FILTER_MICROSOFT_ACCESS_DATABASE_MDB = (
    "Microsoft Access Database (*.mdb)"
)
OPEN_FILES_DIALOG_MESSAGE_THIS_REMOVES_ONLY_THE_SAVED_CONNECTION = (
    "\n\nThis removes only the saved connection. The server database will not be "
    "deleted."
)
OPEN_FILES_DIALOG_MESSAGE_ARE_YOU_SURE_YOU_WANT_TO = (
    'Are you sure you want to remove "{item_name}" from the list?'
)
# Dialogs, module dialogs.options.dialog
OPTIONS_DIALOG_MESSAGE_THIS_WILL_RESET_ALL_THE_PROGRAM = (
    "This will reset all the program options and window settings\nto the original "
    "defaults.\nThis cannot be undone. Do you want to reset these now?"
)
# Dialogs, module dialogs.options.font_dialog
FONT_DIALOG_LABEL_AABBYYZZ = "AaBbYyZz"
# Dialogs, module dialogs.options.fonts_colors_tab
FONTS_COLORS_TAB_ITEM_TEXT = "Text"
FONTS_COLORS_TAB_ITEM_AREA_LABEL = "Area Label"
FONTS_COLORS_TAB_ITEM_DIMENSION_LINE = "Dimension Line"
FONTS_COLORS_TAB_ITEM_DEFAULT_STYLE_LABEL = "Default Style Label"
FONTS_COLORS_TAB_ITEM_HIGHLIGHT = "Highlight"
FONTS_COLORS_TAB_ITEM_HOTLINK = "Hotlink"
FONTS_COLORS_TAB_ITEM_INACTIVE_OBJECTS = "Inactive Objects"
# Dialogs, module dialogs.set_scale_dialog
SET_SCALE_DIALOG_TITLE_INVALID_SCALE = "Invalid Scale"
# Dialogs, module dialogs.synchronization_conflict_dialog
SYNCHRONIZATION_CONFLICT_DIALOG_BUTTON_RELOAD = "Reload"
SYNCHRONIZATION_CONFLICT_DIALOG_BUTTON_DISCARD_DRAFT = "Discard Draft"
SYNCHRONIZATION_CONFLICT_DIALOG_BUTTON_CANCEL = "Cancel"
# Handlers, module handlers.export_handler
EXPORT_HANDLER_MESSAGE_SUCCESSFULLY_EXPORTED_PAGE_TO = (
    "Successfully exported page to {filename}"
)
EXPORT_HANDLER_TITLE_EXPORT_PAGES_AS_PDF = "Export {valid_pages_count} Pages as PDF"
EXPORT_HANDLER_TITLE_EXPORT_PAGE_AS_PDF = "Export Page as PDF"
EXPORT_HANDLER_FILE_FILTER_ALL_FILES = "{format_name} (*.{extension});;All files (*.*)"
# Handlers, module handlers.project_write_handler
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_PASTED_PASTE_ONLY_THE_MISSING_BIDS = (
    "Bids pasted: {pasted_count} of {bid_count}. The paste did not finish. Paste "
    "only the missing bids again."
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_PASTED_REOPEN_THE_DATABASE = (
    "Bids pasted: {pasted_count} of {bid_count}. The paste did not finish and the "
    "project tree could not be refreshed. Reopen the database, then paste only the "
    "missing bids."
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_COPIED_MOVE_THOSE_COPIES = (
    "Bids copied: {pasted_count} of {bid_count}. The paste did not finish. Copies "
    "still beside the original bid: {unassigned_count}. Move those copies instead of "
    "pasting them again."
)
PROJECT_WRITE_HANDLER_MESSAGE_BIDS_COPIED_REOPEN_THE_DATABASE = (
    "Bids copied: {pasted_count} of {bid_count}. The paste did not finish and the "
    "project tree could not be refreshed. Copies still beside the original bid: "
    "{unassigned_count}. Reopen the database, then move those copies instead of "
    "pasting them again."
)
PROJECT_WRITE_HANDLER_MESSAGE_MOVE_THIS_BID_TO_DELETED_BIDS = (
    "Move this bid to Deleted Bids?\nYou can permanently delete it from there."
)
PROJECT_WRITE_HANDLER_MESSAGE_MOVE_BIDS_TO_DELETED_BIDS_YOU = (
    "Move {bid_count} bids to Deleted Bids?\n"
    "You can permanently delete them from there."
)
PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_THIS_BID_AND_ALL = (
    "Permanently delete this bid and all its data?\nThis cannot be undone."
)
PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_BIDS_AND_ALL_THEIR = (
    "Permanently delete {bid_count} bids and all their data?\nThis cannot be undone."
)
PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_THIS_EMPTY_PROJECT_THIS = (
    "Permanently delete this empty project?\nThis cannot be undone."
)
PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_EMPTY_PROJECTS_THIS_CANNOT = (
    "Permanently delete {project_count} empty projects?\nThis cannot be undone."
)
# Services, module services.ai_sidecar_rebind_prompt
AI_SIDECAR_REBIND_PROMPT_MESSAGE_AI_TAKEOFF_LEVELS_AND_ASSUMPTIONS_WERE = (
    "AI takeoff levels and assumptions were saved for a bid with the same name and "
    "page count in another database file. Use them for this database?"
)
AI_SIDECAR_REBIND_PROMPT_TITLE_AI_TAKEOFF_DATA = "AI Takeoff Data"
# Services, module services.ai_undo_refusal_notice
AI_UNDO_REFUSAL_NOTICE_BUTTON_DISCARD_ENTRY = "Discard Entry"
AI_UNDO_REFUSAL_NOTICE_MESSAGE_YOUR_OLDER_UNDO_STEPS_STAY_BLOCKED = (
    "Your older undo steps stay blocked while this entry is on top of the undo "
    "history. Discard Entry removes it from the history; the AI changes stay in "
    "the bid and can be edited or deleted by hand."
)
AI_UNDO_REFUSAL_NOTICE_TITLE_UNDO_AI_CHANGE = "Undo AI Change"
AI_UNDO_REFUSAL_NOTICE_MESSAGE_THE_ENTRY_COULD_NOT_BE_DISCARDED = (
    "The entry could not be discarded because another undo or redo is still "
    "running. Try again when it has finished."
)
# Services, module services.undo_redo_service
UNDO_REDO_SERVICE_TITLE_UNDO = "Undo"
UNDO_REDO_SERVICE_TITLE_REDO = "Redo"
UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE = (
    "The change could not be undone. It is still in the undo history."
)
UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE = (
    "The change could not be redone. It is still in the redo history."
)
UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE_BECAUSE = (
    "The change could not be undone because the page or item it belongs to no "
    "longer exists. It is still in the undo history."
)
UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE_BECAUSE = (
    "The change could not be redone because the page or item it belongs to no "
    "longer exists. It was removed from the redo history."
)
UNDO_REDO_SERVICE_MESSAGE_THE_LOCAL_HISTORY_MUTATION_FAILED_BEFORE = (
    "The local history mutation failed before completion."
)
# Utils, module utils.annotation_style_controls
ANNOTATION_STYLE_CONTROLS_ACTION_SELECT_FONT_COLOR = "Select Font Color..."
# Utils, module utils.dialog
UTILS_DIALOG_TITLE_DELETE_ITEM = "Delete Item"
# Utils, module utils.image_show_mode
IMAGE_SHOW_MODE_ITEM_ORIGINAL = "Original"
IMAGE_SHOW_MODE_ITEM_OVERLAY = "Overlay"
IMAGE_SHOW_MODE_ITEM_BOTH = "Both"
# Utils, module utils.messagebox
MESSAGEBOX_BUTTON_GO_BACK = "Go Back"
MESSAGEBOX_BUTTON_SAVE_ANYWAY = "Save Anyway"
MESSAGEBOX_MESSAGE_THE_PAGE_CONTAINS_TAKEOFF_ANNOTATION_OR = (
    'The page "{page_name}" contains takeoff, annotation, or comments. Deleting '
    "this page will remove the page and anything on it, in the Base Bid, and any "
    "Alternates or Change Orders.\n\nDeleting a page cannot be undone. Are you "
    "sure you want to delete this page?"
)
# Utils, module utils.named_view_validation
NAMED_VIEW_VALIDATION_MESSAGE_NAMED_VIEW_SHOULD_HAVE_A_UNIQUE = (
    "Named view should have a unique name."
)
NAMED_VIEW_VALIDATION_MESSAGE_NAMED_VIEW_NAME_CANNOT_BE_EMPTY = (
    "Named view name cannot be empty."
)
# Utils, module utils.overlay_context_menu
OVERLAY_CONTEXT_MENU_FILE_FILTER_IMAGES_PDF_TIF_TIFF_ALL_FILES = (
    "Images (*.pdf *.tif *.tiff);;All Files (*)"
)
# Builders, module builders.component_builder
COMPONENT_BUILDER_LABEL_SETTINGS = "Settings"
COMPONENT_BUILDER_LABEL_ZOOM = "Zoom"
# Components, module components.area_combo
AREA_COMBO_LABEL_UNASSIGNED = "(Unassigned)"
AREA_COMBO_LABEL_ALL_AREAS = "(All Areas)"
AREA_COMBO_LABEL_AREAS_NOT_READ = "(Areas not read)"
# Components, module components.condition_summary
CONDITION_SUMMARY_LABEL_GROUP_BY_PAGE = "Group By Page"
CONDITION_SUMMARY_LABEL_GROUP_BY_TYPE = "Group By Type"
CONDITION_SUMMARY_LABEL_GROUP_BY_AREA = "Group By Area"
# Components, module components.conditions_sidebar
CONDITIONS_SIDEBAR_LABEL_SELECT_OBJECTS = "Select Objects"
CONDITIONS_SIDEBAR_LABEL_FOLDER = "Folder"
CONDITIONS_SIDEBAR_LABEL_CONDITION = "Condition"
CONDITIONS_SIDEBAR_LABEL_CHANGE_PROPERTIES = "Change Properties"
CONDITIONS_SIDEBAR_LABEL_DELETE = "Delete"
CONDITIONS_SIDEBAR_LABEL_PASTE = "Paste"
CONDITIONS_SIDEBAR_LABEL_COPY = "Copy"
CONDITIONS_SIDEBAR_LABEL_CUT = "Cut"
CONDITIONS_SIDEBAR_LABEL_DUPLICATE_AND_REASSIGN_TAKEOFF = (
    "Duplicate and Reassign Takeoff"
)
CONDITIONS_SIDEBAR_LABEL_DUPLICATE = "Duplicate"
CONDITIONS_SIDEBAR_LABEL_RENAME = "Rename"
CONDITIONS_SIDEBAR_TITLE_SET_LAYER = "Set Layer"
CONDITIONS_SIDEBAR_TITLE_SET_TYPE = "Set Type"
CONDITIONS_SIDEBAR_LABEL_COLLAPSE_ALL_FOLDERS = "Collapse All Folders"
CONDITIONS_SIDEBAR_LABEL_EXPAND_ALL_FOLDERS = "Expand All Folders"
CONDITIONS_SIDEBAR_LABEL_COLLAPSE_ALL_TYPES = "Collapse All Types"
CONDITIONS_SIDEBAR_LABEL_EXPAND_ALL_TYPES = "Expand All Types"
CONDITIONS_SIDEBAR_LABEL_GROUP_BY_TYPE = "Group by Type"
# Components, module components.plan_view.view
PLAN_VIEW_VIEW_TOOLTIP_ALIGN_RIGHT = "Align right"
PLAN_VIEW_VIEW_TOOLTIP_ALIGN_CENTER = "Align center"
PLAN_VIEW_VIEW_TOOLTIP_ALIGN_LEFT = "Align left"
PLAN_VIEW_VIEW_TOOLTIP_UNDERLINE = "Underline"
PLAN_VIEW_VIEW_TOOLTIP_ITALIC = "Italic"
PLAN_VIEW_VIEW_TOOLTIP_BOLD = "Bold"
# Components, module components.project_tree_view
PROJECT_TREE_VIEW_LABEL_DELETE = "Delete"
PROJECT_TREE_VIEW_LABEL_DUPLICATE = "Duplicate"
PROJECT_TREE_VIEW_LABEL_CLOSE = "Close"
PROJECT_TREE_VIEW_LABEL_OPEN = "Open..."
PROJECT_TREE_VIEW_LABEL_DATABASE = "Database"
PROJECT_TREE_VIEW_LABEL_FOLDER = "Folder"
PROJECT_TREE_VIEW_LABEL_PROJECT = "Project"
PROJECT_TREE_VIEW_LABEL_FILE = ".{format_key} File..."
PROJECT_TREE_VIEW_LABEL_TO_OSP_FILE = "To .osp File"
PROJECT_TREE_VIEW_LABEL_TO_OST_FILE = "To .ost File"
PROJECT_TREE_VIEW_LABEL_TO_PDF_FILE = "To .pdf File"
PROJECT_TREE_VIEW_LABEL_TO_FILE = "To .{fmt} File"
# Coordinators, module coordinators.ui_event_coordinator
UI_EVENT_COORDINATOR_TITLE_DEFAULT_LAYERS = "Default Layers"
UI_EVENT_COORDINATOR_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION = (
    "This item changed in another session. Reload the database before saving again."
)
UI_EVENT_COORDINATOR_MESSAGE_LOADING_BID_PAGES = "Loading bid pages..."
UI_EVENT_COORDINATOR_TITLE_ADJUST_IMAGES = "Adjust Images"
UI_EVENT_COORDINATOR_TITLE_SET_SCALE = "Set Scale"
UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_SCALE_COULD_NOT_BE = (
    "The page scale could not be saved, so the previous scale is kept."
)
UI_EVENT_COORDINATOR_TITLE_MOVE_LAYER = "Move Layer"
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_COULD_NOT_BE_MOVED = (
    "The layer could not be moved."
)
UI_EVENT_COORDINATOR_TITLE_RENAME_LAYER = "Rename Layer"
UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_COULD_NOT_BE_RENAMED = (
    "The layer could not be renamed."
)
UI_EVENT_COORDINATOR_TITLE_LAYER_CREATION = "Layer Creation"
UI_EVENT_COORDINATOR_TITLE_LAYER_UPDATE = "Layer Update"
# Dialogs, module dialogs.ai_changeset_review_dialog
AI_CHANGESET_REVIEW_DIALOG_LABEL_ACCEPT = "Accept"
AI_CHANGESET_REVIEW_DIALOG_LABEL_REJECT = "Reject"
AI_CHANGESET_REVIEW_DIALOG_LABEL_LEVELS_AND_ASSUMPTIONS_ARE_STORED_ON = (
    "Levels and assumptions are stored on this computer only; other users of this "
    "SQL database will not see them."
)
AI_CHANGESET_REVIEW_DIALOG_LABEL_AN_AI_CLIENT_ASKED_TO_APPLY = (
    "An AI client asked to apply these changes to the open bid. Nothing is written "
    "until you accept. Text from the AI and from drawings is shown as it was "
    "received."
)
AI_CHANGESET_REVIEW_DIALOG_LABEL_CHECKING_THE_DRAWING_FILE = (
    "Checking the drawing file..."
)
AI_CHANGESET_REVIEW_DIALOG_LABEL_OVERRIDE = "Override"
AI_CHANGESET_REVIEW_DIALOG_LABEL_OUTLINE_NOT_CHECKED_FOR_GAPS = (
    "Region {region_number}: {condition_name}, {area_sf:,.2f} SF. This outline was "
    "not checked for gaps."
)
AI_CHANGESET_REVIEW_DIALOG_LABEL_I_CHECKED_THIS_OUTLINE = (
    "I checked this outline (region {region_number})"
)
AI_CHANGESET_REVIEW_DIALOG_LABEL_ONE_REGION_NEEDS_CONFIRMATION = (
    "1 region still needs your confirmation."
)
AI_CHANGESET_REVIEW_DIALOG_LABEL_REGIONS_NEED_CONFIRMATION = (
    "{region_count} regions still need your confirmation."
)
# Dialogs, module dialogs.condition_types_dialog
CONDITION_TYPES_DIALOG_LABEL_DELETE = "Delete"
CONDITION_TYPES_DIALOG_LABEL_NEW = "New"
CONDITION_TYPES_DIALOG_LABEL_CANCEL = "Cancel"
CONDITION_TYPES_DIALOG_LABEL_OK = "OK"
CONDITION_TYPES_DIALOG_LABEL_SELECT = "Select"
# Dialogs, module dialogs.cover_sheet.dialog
COVER_SHEET_DIALOG_LABEL_BID_TIME = "Bid time:"
COVER_SHEET_DIALOG_LABEL_BID_DATE = "Bid date:"
COVER_SHEET_DIALOG_LABEL_ESTIMATOR = "Estimator:"
COVER_SHEET_DIALOG_LABEL_JOB_NO = "Job No.:"
COVER_SHEET_DIALOG_LABEL_PROJECT_NAME = "Project name:"
COVER_SHEET_DIALOG_LABEL_NO = "No.:"
COVER_SHEET_DIALOG_LABEL_NEW_FOLDER = "New Folder"
COVER_SHEET_DIALOG_LABEL_JOB_STATUS = "Job status:"
COVER_SHEET_DIALOG_TOOLTIP_DELETE = "Delete"
COVER_SHEET_DIALOG_TOOLTIP_DUPLICATE_PAGES = "Duplicate pages"
COVER_SHEET_DIALOG_TOOLTIP_INSERT_NEW_IMAGE_PAGE = "Insert new image page"
COVER_SHEET_DIALOG_TOOLTIP_INSERT_NEW_BLANK_PAGE = "Insert new blank page"
COVER_SHEET_DIALOG_TOOLTIP_NEW_FOLDER = "New folder"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_LABEL_COND_NO = "Cond. No."
EDIT_CONDITION_DIALOG_LABEL_ELEVATION = "Elevation"
EDIT_CONDITION_DIALOG_LABEL_LAYER = "Layer"
EDIT_CONDITION_DIALOG_LABEL_NAME = "Name"
EDIT_CONDITION_DIALOG_LABEL_TYPE = "Type"
EDIT_CONDITION_DIALOG_LABEL_STYLE = "Style"
EDIT_CONDITION_DIALOG_LABEL_DISPLAY_SIZE = "Display Size %"
EDIT_CONDITION_DIALOG_LABEL_SLOPE = "Slope"
EDIT_CONDITION_DIALOG_LABEL_DEPTH = "Depth"
EDIT_CONDITION_DIALOG_LABEL_SHAPE = "Shape"
EDIT_CONDITION_DIALOG_LABEL_SPACING = "Spacing"
EDIT_CONDITION_DIALOG_LABEL_PATTERN = "Pattern"
EDIT_CONDITION_DIALOG_LABEL_COLOR = "Color"
EDIT_CONDITION_DIALOG_LABEL_UOM = "UOM"
EDIT_CONDITION_DIALOG_LABEL_QUANTITY = "Quantity {number}"
EDIT_CONDITION_DIALOG_LABEL_GAP = "Gap"
EDIT_CONDITION_DIALOG_LABEL_TILE = "Tile"
EDIT_CONDITION_DIALOG_LABEL_ROUND_TO = "Round to"
EDIT_CONDITION_DIALOG_LABEL_ADD_LENGTH = "Add Length"
# Dialogs, module dialogs.employee_detail_dialog
EMPLOYEE_DETAIL_DIALOG_LABEL_E_MAIL = "E-mail:"
EMPLOYEE_DETAIL_DIALOG_LABEL_MOBILE_PHONE = "Mobile phone:"
EMPLOYEE_DETAIL_DIALOG_LABEL_HOME_PHONE = "Home phone:"
EMPLOYEE_DETAIL_DIALOG_LABEL_STATE = "State:"
EMPLOYEE_DETAIL_DIALOG_LABEL_ZIP = "Zip:"
EMPLOYEE_DETAIL_DIALOG_LABEL_CITY = "City:"
EMPLOYEE_DETAIL_DIALOG_LABEL_ADDRESS_2 = "Address 2:"
EMPLOYEE_DETAIL_DIALOG_LABEL_ADDRESS_1 = "Address 1:"
EMPLOYEE_DETAIL_DIALOG_LABEL_PAY_CLASS = "Pay class:"
EMPLOYEE_DETAIL_DIALOG_LABEL_LAST_NAME = "Last name:"
EMPLOYEE_DETAIL_DIALOG_LABEL_EMP_NO = "Emp. No.:"
EMPLOYEE_DETAIL_DIALOG_LABEL_FIRST_NAME = "First name:"
# Dialogs, module dialogs.layers_dialog
LAYERS_DIALOG_LABEL_MOVE_DOWN = "Move Down"
LAYERS_DIALOG_LABEL_MOVE_UP = "Move Up"
LAYERS_DIALOG_LABEL_DELETE = "Delete"
LAYERS_DIALOG_LABEL_NEW = "New"
LAYERS_DIALOG_LABEL_UNCHECK_ALL = "Uncheck All"
LAYERS_DIALOG_LABEL_CHECK_ALL = "Check All"
LAYERS_DIALOG_LABEL_CANCEL = "Cancel"
LAYERS_DIALOG_LABEL_SELECT = "Select"
LAYERS_DIALOG_LABEL_OK = "OK"
# Dialogs, module dialogs.new_database_type_dialog
NEW_DATABASE_TYPE_DIALOG_TITLE_MICROSOFT_SQL_SERVER_DATABASE = (
    "Microsoft SQL Server Database"
)
NEW_DATABASE_TYPE_DIALOG_LABEL_CLICK_HERE_IF_YOU_ARE_A_MEMBER = (
    "Click here if you are a member of the company IT Department\nand are wanting "
    "to setup an enterprise database server."
)
NEW_DATABASE_TYPE_DIALOG_TITLE_MICROSOFT_ACCESS_DATABASE_MOST_USERS = (
    "Microsoft Access Database (Most Users)"
)
NEW_DATABASE_TYPE_DIALOG_LABEL_CLICK_HERE_IF_YOU_ARE_A_STANDARD_USER = (
    "Click here if you are a standard user and are not sure which\noption is best."
)
# Dialogs, module dialogs.options.mcp_setup_tab
MCP_SETUP_TAB_LABEL_AI_TAKEOFF_FOR_CLAUDE_DESKTOP_OR = (
    "AI takeoff for Claude Desktop or Cursor"
)
MCP_SETUP_TAB_BUTTON_COPY_AI_TAKEOFF_JSON = "Copy AI Takeoff JSON"
MCP_SETUP_TAB_LABEL_AI_TAKEOFF_PREVIEW = "AI takeoff (preview)"
MCP_SETUP_TAB_LABEL_CODEX_CLI_COMMAND = "Codex CLI command"
MCP_SETUP_TAB_BUTTON_COPY_SETUP_COMMAND = "Copy Setup Command"
MCP_SETUP_TAB_LABEL_CODEX_CONFIG_TOML = "Codex config.toml"
MCP_SETUP_TAB_BUTTON_COPY_CODEX_TOML = "Copy Codex TOML"
MCP_SETUP_TAB_LABEL_CODEX = "Codex"
MCP_SETUP_TAB_LABEL_CLAUDE_DESKTOP_OR_CURSOR = "Claude Desktop or Cursor"
MCP_SETUP_TAB_BUTTON_COPY_SETUP_JSON = "Copy Setup JSON"
# Handlers, module handlers.condition_action_handler
CONDITION_ACTION_HANDLER_TITLE_CONDITION_TYPES = "Condition Types"
CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION = "Create Condition"
CONDITION_ACTION_HANDLER_TITLE_MOVE_CONDITIONS = "Move Conditions"
CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITIONS = "Delete Conditions"
CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION_FOLDER = "Create Condition Folder"
CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION_FOLDER = "Rename Condition Folder"
CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION = "Rename Condition"
CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITION_FOLDERS = "Delete Condition Folders"
CONDITION_ACTION_HANDLER_TITLE_MOVE_CONDITION = "Move Condition"
CONDITION_ACTION_HANDLER_TITLE_UPDATE_CONDITIONS = "Update Conditions"
CONDITION_ACTION_HANDLER_TITLE_SAVE_CONDITION = "Save Condition"
# Handlers, module handlers.export_handler
EXPORT_HANDLER_TITLE_EXPORT_BID_AS_OST = "Export Bid as OST"
EXPORT_HANDLER_TITLE_EXPORT_BID_AS_OSP_PACKAGE = "Export Bid as OSP Package"
# Handlers, module handlers.project_write_handler
PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_BID = "Duplicate Bid"
PROJECT_WRITE_HANDLER_TITLE_RENAME_PROJECT = "Rename Project"
PROJECT_WRITE_HANDLER_TITLE_NEW_PROJECT = "New Project"
PROJECT_WRITE_HANDLER_TITLE_MOVE_BIDS = "Move Bids"
PROJECT_WRITE_HANDLER_TITLE_PASTE_BIDS = "Paste Bids"
PROJECT_WRITE_HANDLER_TITLE_RESTORE_BIDS = "Restore Bids"
# Services, module services.ai_changeset_applier
AI_CHANGESET_APPLIER_LABEL_AI_PAGE_SCALE = "AI: page scale {sf1:g} : {sf2:g}"
AI_CHANGESET_APPLIER_LABEL_AI_SUMMARY = "AI: {summary}"
AI_CHANGESET_APPLIER_LABEL_AI_TAKEOFFS = "AI: takeoffs"
AI_CHANGESET_APPLIER_MESSAGE_AI_CHANGESETS_CANNOT_BE_REDONE_ASK = (
    "AI changesets cannot be redone. Ask the AI to propose it again."
)
# Utils, module utils.overlay_context_menu
OVERLAY_CONTEXT_MENU_LABEL_OVERLAY = "Overlay"
# Utils, module utils.view_context_menu
VIEW_CONTEXT_MENU_TITLE_ROTATE_FLIP = "Rotate/Flip"
VIEW_CONTEXT_MENU_TITLE_ZOOM = "Zoom"
VIEW_CONTEXT_MENU_TITLE_TOOLS = "Tools"
# Components, module components.mesh_view
MESH_VIEW_LABEL_PASTE = "Paste"
# Components, module components.plan_view.components.input_handler
INPUT_HANDLER_LABEL_DELETE = "Delete"
INPUT_HANDLER_LABEL_PASTE = "Paste"
# Utils, module utils.view_context_menu
VIEW_CONTEXT_MENU_LABEL_DELETE_PAGE = "Delete Page"
VIEW_CONTEXT_MENU_LABEL_RENAME_PAGE = "Rename Page..."
# Components, module components.condition_summary
CONDITION_SUMMARY_HEADER_NO = "No."
CONDITION_SUMMARY_HEADER_NAME = "Name"
CONDITION_SUMMARY_HEADER_HEIGHT = "Height"
CONDITION_SUMMARY_HEADER_AREA = "Area"
CONDITION_SUMMARY_HEADER_QUANTITY_1 = "Quantity 1"
CONDITION_SUMMARY_HEADER_QUANTITY_2 = "Quantity 2"
CONDITION_SUMMARY_HEADER_QUANTITY_3 = "Quantity 3"
CONDITION_SUMMARY_HEADER_NOTES = "Notes"
# Components, module components.pan_sidebar
PAN_SIDEBAR_LABEL_NO_PAGE_OPEN = "No page open"
# Components, module components.splash_screen
SPLASH_SCREEN_TITLE_OST_VISUALIZER = "OST Visualizer"
# Coordinators, module coordinators.ui_event_coordinator
UI_EVENT_COORDINATOR_TITLE_REPLACE_OVERLAY_IMAGE = "Replace Overlay Image"
UI_EVENT_COORDINATOR_TITLE_REMOVE_OVERLAY_IMAGE = "Remove Overlay Image"
# Dialogs, module dialogs.cover_sheet.dialog
COVER_SHEET_DIALOG_ITEM_CUSTOM = "Custom"
COVER_SHEET_DIALOG_ITEM_UNKNOWN = "Unknown ({uid})"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_MESSAGE_USE_METERS_OR_CENTIMETERS_FOR_EXAMPLE = (
    'Use meters or centimeters, for example "3.2 m" or "320 cm".'
)
EDIT_CONDITION_DIALOG_MESSAGE_USE_FEET_AND_INCHES_WITH_UNIT = (
    "Use feet and inches with unit marks, for example 10' 6\"."
)
# Dialogs, module dialogs.job_statuses_dialog
JOB_STATUSES_DIALOG_TITLE_JOB_STATUSES = "Job Statuses"
# Dialogs, module dialogs.license_dialog
LICENSE_DIALOG_STATUS_HARDWARE_ID_UNAVAILABLE = "Hardware ID Unavailable"
LICENSE_DIALOG_STATUS_ACTIVATED = "Activated"
LICENSE_DIALOG_STATUS_NOT_ACTIVATED = "Not Activated"
# Dialogs, module dialogs.payroll_class_dialog
PAYROLL_CLASS_DIALOG_TITLE_PAYROLL_CLASS_LIST = "Payroll Class List"
# Services, module services.ai_changeset_approval
AI_CHANGESET_APPROVAL_MESSAGE_THE_CHANGE_COULD_NOT_BE_APPLIED = (
    "The change could not be applied. Nothing was accepted; ask the AI to propose "
    "it again."
)
# Services, module services.ai_sidecar_rebind_prompt
AI_SIDECAR_REBIND_PROMPT_MESSAGE_THE_OPEN_BID_CHANGED_BEFORE_YOU = (
    "The open bid changed before you confirmed, so nothing was rebound. You will "
    "be asked again for that bid."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_THE_AI_TAKEOFF_DATA_ALREADY_BELONGS = (
    "The AI takeoff data already belongs to this bid, so nothing was rebound."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_NO_AI_TAKEOFF_DATA_WAS_FOUND = (
    "No AI takeoff data was found for this bid, so nothing was rebound."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_THE_AI_TAKEOFF_DATA_NO_LONGER = (
    "The AI takeoff data no longer matches this bid, so nothing was rebound."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_THE_AI_TAKEOFF_DATA_IS_DAMAGED = (
    "The AI takeoff data for this bid is damaged, so nothing was rebound."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_AI_TAKEOFF_DATA_CANNOT_BE_STORED = (
    "AI takeoff data cannot be stored for this database, so nothing was rebound."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_THE_AI_TAKEOFF_DATA_COULD_NOT = (
    "The AI takeoff data could not be rebound."
)
AI_SIDECAR_REBIND_PROMPT_MESSAGE_REBOUND = "Rebound."
# Services, module services.ai_takeoff_bridge
AI_TAKEOFF_BRIDGE_MESSAGE_NO_COMPLETE_REQUEST_WAS_RECEIVED_IN = (
    "No complete request was received in time."
)
AI_TAKEOFF_BRIDGE_MESSAGE_REQUEST_TOO_LARGE = "Request too large."
AI_TAKEOFF_BRIDGE_MESSAGE_MALFORMED_REQUEST = "Malformed request."
AI_TAKEOFF_BRIDGE_MESSAGE_SESSION_CREDENTIAL_REJECTED = "Session token rejected."
AI_TAKEOFF_BRIDGE_MESSAGE_THIS_COMMAND_IS_NOT_AVAILABLE = (
    "This command is not available."
)
AI_TAKEOFF_BRIDGE_MESSAGE_UNKNOWN_OR_MALFORMED_ARGUMENTS = (
    "Unknown or malformed arguments."
)
AI_TAKEOFF_BRIDGE_MESSAGE_AI_TAKEOFF_IS_NOT_ENABLED_OR = (
    "AI takeoff is not enabled or not available for the open bid."
)
AI_TAKEOFF_BRIDGE_MESSAGE_THE_COMMAND_FAILED = "The command failed."
AI_TAKEOFF_BRIDGE_MESSAGE_OST_VISUALIZER_IS_BUSY_WITH_OTHER = (
    "OST Visualizer is busy with other AI takeoff requests. Try again shortly."
)
# Services, module services.annotation_history
ANNOTATION_HISTORY_MESSAGE_A_HOTLINK_CANNOT_BE_RESTORED_BECAUSE = (
    "A hotlink cannot be restored because the Named View it points to is no longer "
    "the same Named View: it was deleted without being restored, or another Named "
    "View took its place."
)
# Utils, module utils.annotation_delete
ANNOTATION_DELETE_MESSAGE_THIS_NAMED_VIEW_HAS_HOTLINKS_CONNECTED = (
    "This named view has hotlinks connected to it.\nDo you want to delete it and "
    "the associated hotlinks?"
)
# Utils, module utils.messagebox
MESSAGEBOX_MESSAGE_THE_DATABASE_MAY_BE_LOCKED_BY = (
    "The database may be locked by another application."
)
MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE = (
    "An unexpected error stopped the save. Please try again; if the problem continues, "
    "contact support."
)
# Utils, module utils.view_context_menu
VIEW_CONTEXT_MENU_ACTION_BACKOUT = "Backout"
VIEW_CONTEXT_MENU_ACTION_ROTATE_TAKEOFF_LEFT = "Rotate Takeoff Left"
VIEW_CONTEXT_MENU_ACTION_ROTATE_TAKEOFF_RIGHT = "Rotate Takeoff Right"
VIEW_CONTEXT_MENU_ACTION_FLIP_TAKEOFF_HORIZONTAL = "Flip Takeoff Horizontal"
VIEW_CONTEXT_MENU_ACTION_FLIP_TAKEOFF_VERTICAL = "Flip Takeoff Vertical"
VIEW_CONTEXT_MENU_ACTION_ROTATE_IMAGE_LEFT = "Rotate Image Left"
VIEW_CONTEXT_MENU_ACTION_ROTATE_IMAGE_RIGHT = "Rotate Image Right"
VIEW_CONTEXT_MENU_ACTION_FLIP_IMAGE_HORIZONTAL = "Flip Image Horizontal"
VIEW_CONTEXT_MENU_ACTION_FLIP_IMAGE_VERTICAL = "Flip Image Vertical"
VIEW_CONTEXT_MENU_ACTION_CUT = "Cut"
VIEW_CONTEXT_MENU_ACTION_COPY = "Copy"
VIEW_CONTEXT_MENU_ACTION_PASTE = "Paste"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_ITEM_LINEAR = "Linear"
EDIT_CONDITION_DIALOG_ITEM_AREA = "Area"
EDIT_CONDITION_DIALOG_ITEM_COUNT = "Count"
EDIT_CONDITION_DIALOG_ITEM_ATTACHMENT = "Attachment"
EDIT_CONDITION_DIALOG_ITEM_SQUARE = "Square"
EDIT_CONDITION_DIALOG_ITEM_CIRCLE = "Circle"
EDIT_CONDITION_DIALOG_ITEM_TRIANGLE = "Triangle"
EDIT_CONDITION_DIALOG_ITEM_RECTANGLE = "Rectangle"
EDIT_CONDITION_DIALOG_ITEM_ELLIPSE = "Ellipse"
EDIT_CONDITION_DIALOG_ITEM_DIAMOND = "Diamond"
EDIT_CONDITION_DIALOG_ITEM_HEXAGON = "Hexagon"
EDIT_CONDITION_DIALOG_ITEM_OCTAGON = "Octagon"
EDIT_CONDITION_DIALOG_ITEM_NONE = "None"
EDIT_CONDITION_DIALOG_ITEM_SOLID = "Solid"
EDIT_CONDITION_DIALOG_ITEM_HORIZONTAL = "Horizontal"
EDIT_CONDITION_DIALOG_ITEM_VERTICAL = "Vertical"
EDIT_CONDITION_DIALOG_ITEM_BACKWARD_DIAGONAL = "Backward Diagonal"
EDIT_CONDITION_DIALOG_ITEM_FORWARD_DIAGONAL = "Forward Diagonal"
EDIT_CONDITION_DIALOG_ITEM_CROSSHATCH = "Crosshatch"
EDIT_CONDITION_DIALOG_ITEM_DIAGONAL_CROSSHATCH = "Diagonal Crosshatch"
EDIT_CONDITION_DIALOG_ITEM_TRANSPARENT = "Transparent"
# Dialogs, module dialogs.set_scale_dialog
SET_SCALE_DIALOG_ITEM_ARCHITECTURAL = "Architectural"
SET_SCALE_DIALOG_ITEM_CIVIL = "Civil"
SET_SCALE_DIALOG_ITEM_METRIC = "Metric"
# Dialogs, module dialogs.update_dialog
# Handlers, module handlers.project_write_handler
PROJECT_WRITE_HANDLER_LABEL_PROJECT_DATA = "Reloading project data"
PROJECT_WRITE_HANDLER_LABEL_BID_DATA = "Writing bid data"
PROJECT_WRITE_HANDLER_LABEL_PROJECT_ASSIGNMENT = "Assigning the project"
PROJECT_WRITE_HANDLER_LABEL_BID_OF = "Bid {index} of {total}"
# Controllers, module controllers.menu_controller
MENU_CONTROLLER_TITLE_JOB_STATUSES = "Job Statuses"
MENU_CONTROLLER_TITLE_EMPLOYEES = "Employees"
MENU_CONTROLLER_TITLE_PAYROLL_CLASSES = "Payroll Classes"
# Coordinators, module coordinators.ui_event_coordinator
UI_EVENT_COORDINATOR_TITLE_EMPLOYEES = "Employees"
UI_EVENT_COORDINATOR_TITLE_PAYROLL_CLASSES = "Payroll Classes"
UI_EVENT_COORDINATOR_TITLE_JOB_STATUSES = "Job Statuses"
UI_EVENT_COORDINATOR_TITLE_NEW_DEFAULT_LAYER = "New Default Layer"
UI_EVENT_COORDINATOR_TITLE_DELETE_DEFAULT_LAYER = "Delete Default Layer"
# Dialogs, module dialogs.adjust_images_dialog
ADJUST_IMAGES_DIALOG_ITEM_ORIGINAL_ROTATION = "Original rotation"
ADJUST_IMAGES_DIALOG_ITEM_90_COUNTERCLOCKWISE = "90 (counterclockwise)"
ADJUST_IMAGES_DIALOG_ITEM_270_90_CLOCKWISE = "270 (90 clockwise)"
# Handlers, module handlers.condition_action_handler
CONDITION_ACTION_HANDLER_TITLE_NEW_LAYER = "New Layer"
CONDITION_ACTION_HANDLER_TITLE_DELETE_LAYER = "Delete Layer"
CONDITION_ACTION_HANDLER_TITLE_RENAME_LAYER = "Rename Layer"
CONDITION_ACTION_HANDLER_TITLE_MOVE_LAYER = "Move Layer"
# Handlers, module handlers.cover_sheet_handler
COVER_SHEET_HANDLER_TITLE_JOB_STATUSES = "Job Statuses"
COVER_SHEET_HANDLER_TITLE_EMPLOYEES = "Employees"
COVER_SHEET_HANDLER_TITLE_PAYROLL_CLASSES = "Payroll Classes"
# Services, module services.ai_changeset_approval
AI_CHANGESET_APPROVAL_MESSAGE_THE_CHANGESET_COULD_NOT_BE_APPLIED = (
    "The changeset could not be applied."
)
# Components, module components.project_tree_view
PROJECT_TREE_VIEW_ITEM_BID = "Bid {uid}"
# Coordinators, module coordinators.ui_event_coordinator
# Dialogs, module dialogs.ai_changeset_review_dialog
AI_CHANGESET_REVIEW_DIALOG_HEADER_SUBJECT = "Subject"
AI_CHANGESET_REVIEW_DIALOG_HEADER_IMPACT = "Impact"
AI_CHANGESET_REVIEW_DIALOG_HEADER_PROPOSED = "Proposed"
AI_CHANGESET_REVIEW_DIALOG_HEADER_REASON = "Reason"
AI_CHANGESET_REVIEW_DIALOG_HEADER_SHEET = "Sheet"
AI_CHANGESET_REVIEW_DIALOG_HEADER_STATUS = "Status"
AI_CHANGESET_REVIEW_DIALOG_HEADER_CONDITION = "Condition"
AI_CHANGESET_REVIEW_DIALOG_HEADER_TAKEOFFS = "Takeoffs"
AI_CHANGESET_REVIEW_DIALOG_HEADER_AREA_SF = "Area (SF)"
AI_CHANGESET_REVIEW_DIALOG_HEADER_VOLUME_CY = "Volume (CY)"
# Dialogs, module dialogs.cover_sheet.dialog
COVER_SHEET_DIALOG_ITEM_UNAVAILABLE = "{page_index} (Unavailable)"
# Dialogs, module dialogs.edit_condition_dialog
EDIT_CONDITION_DIALOG_LABEL_TILE_X = "Tile X"
EDIT_CONDITION_DIALOG_LABEL_TILE_Y = "Tile Y"
# Dialogs, module dialogs.employee_detail_dialog
EMPLOYEE_DETAIL_DIALOG_MESSAGE_FIRST_NAME_IS_REQUIRED = "First Name is required."
EMPLOYEE_DETAIL_DIALOG_MESSAGE_LAST_NAME_IS_REQUIRED = "Last Name is required."
EMPLOYEE_DETAIL_DIALOG_MESSAGE_EMPLOYEE_NUMBER_IS_REQUIRED = (
    "Employee Number is required."
)
EMPLOYEE_DETAIL_DIALOG_MESSAGE_EMPLOYEE_NUMBER_IS_ALREADY_IN_USE = (
    "Employee Number is already in use by another employee."
)
EMPLOYEE_DETAIL_DIALOG_MESSAGE_THE_CHOSEN_CLASS_NO_LONGER_EXISTS = (
    "The chosen payroll class no longer exists. Check the payroll class before you "
    "click OK."
)
# Dialogs, module dialogs.open_files_dialog
OPEN_FILES_DIALOG_ITEM_ACCESS = "Access"
OPEN_FILES_DIALOG_ITEM_KB = "{size_kb:,} KB"
OPEN_FILES_DIALOG_ITEM_KB_DECIMALS = "{size_kb:,.2f} KB"
# Dialogs, module dialogs.options.mcp_setup_tab
MCP_SETUP_TAB_STATUS_READY_TO_CONNECT_CHECKED_OST_VISUALIZER = (
    "Ready to connect checked OST Visualizer files."
)
MCP_SETUP_TAB_STATUS_READY_AFTER_YOU_CHECK_AT_LEAST = (
    "Ready after you check at least one OST Visualizer file."
)
MCP_SETUP_TAB_STATUS_MCP_HELPER_IS_NOT_INSTALLED_YET = (
    "MCP helper is not installed yet."
)
MCP_SETUP_TAB_STATUS_COPIED_TO_CLIPBOARD = "Copied to clipboard."
# Dialogs, module dialogs.options.options_tab
OPTIONS_TAB_TITLE_CROSSHAIR_COLOR = "Crosshair Color"
# Handlers, module handlers.condition_action_handler
CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_CONDITION = "Failed to save condition."
# Handlers, module handlers.file_operation_handler
FILE_OPERATION_HANDLER_MESSAGE_OPENING_COULD_NOT_COMPLETE = (
    "Opening could not complete."
)
FILE_OPERATION_HANDLER_MESSAGE_OPENING_HAS_NOT_COMPLETED_WITHIN_THE = (
    "Opening has not completed within the waiting period."
)
# Handlers, module handlers.project_write_handler
PROJECT_WRITE_HANDLER_LABEL_SELECTED_BID = "Selected bid"
# Main window, module main_window
MAIN_WINDOW_LABEL_AI_SESSION_FOLDER = "AI %Y-%m-%d %H:%M"
MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_PROJECT_FILES_INTO_THE = (
    "Successfully imported {count} project files into the database."
)
MAIN_WINDOW_MESSAGE_IMPORTED_AS_ORPHANED_BECAUSE_CANNOT_BE = (
    "Imported as orphaned because {project_name} cannot be used as an import target."
)
MAIN_WINDOW_NAME_PROJECT_FILES = "{files_count} project files"
MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_INTO_THE_DATABASE = (
    'Successfully imported "{source_path}" into the database.'
)
MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_AS_ORPHANED_BECAUSE_CANNOT = (
    'Successfully imported "{source_path}" as orphaned because '
    "{deleted_bids_project_name} cannot be used as an import target."
)
MAIN_WINDOW_MESSAGE_AI_TAKEOFF_IS_TURNED_OFF_OR = (
    "AI takeoff is turned off or unavailable for the open bid. Turn it on in Tools "
    "> Options > MCP Setup."
)
MAIN_WINDOW_MESSAGE_YOU_CANNOT_MAKE_THIS_CHANGE_IN = (
    "You cannot make this change in the open bid."
)
MAIN_WINDOW_MESSAGE_SQL_COLLABORATION_RESOURCES_COULD_NOT_BE = (
    "SQL collaboration resources could not be closed safely."
)
MAIN_WINDOW_MESSAGE_IMPORT_IS_NOT_AVAILABLE_FOR_THE = (
    "Import is not available for the selected database."
)
# Services, module services.ai_changeset_applier
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGE_WAS_NOT_SAVED = "The change was not saved."
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_STILL_A_PROPOSAL = (
    "The changeset is still a proposal, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_WAITING_FOR_APPROVAL = (
    "The changeset is waiting for approval, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_STILL_BEING_APPLIED = (
    "The changeset is still being applied. Undo it after it finishes."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_APPLIED_BUT_ITS_RECORD_IS_MISSING = (
    "The changeset was applied, but its record of what it created is missing, so "
    "it cannot be undone."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_REJECTED = (
    "The changeset was rejected, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_DISCARDED = (
    "The changeset was discarded, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_EXPIRED_BEFORE_IT_WAS_APPLIED = (
    "The changeset expired before it was applied, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_OUT_OF_DATE = (
    "The changeset is out of date and was never applied, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_FAILED_TO_APPLY = (
    "The changeset failed to apply, so there is nothing to undo."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_ALREADY_UNDONE = (
    "The changeset was already undone."
)
AI_CHANGESET_APPLIER_MESSAGE_SOMETHING_THIS_CHANGESET_CREATED_WAS_EDITED = (
    "Something this changeset created was edited since. Undo it by hand."
)
AI_CHANGESET_APPLIER_MESSAGE_THE_SCALE_WAS_NOT_SAVED = "The scale was not saved."
# Utils, module utils.annotation_style_controls
ANNOTATION_STYLE_CONTROLS_ACTION_LEFT = "Left"
ANNOTATION_STYLE_CONTROLS_ACTION_CENTER = "Center"
ANNOTATION_STYLE_CONTROLS_ACTION_RIGHT = "Right"
# Visualization, module visualization.exporters.osp_exporter
OSP_EXPORTER_LABEL_COLLECTING = "Collecting {file_name}"
OSP_EXPORTER_STATUS_BUILDING_OST = "Building OST"
OSP_EXPORTER_STATUS_WRITING_METADATA = "Writing metadata"
OSP_EXPORTER_STATUS_COLLECTING_IMAGES = "Collecting images"
OSP_EXPORTER_STATUS_PACKAGING_ARCHIVE = "Packaging archive"
OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING = (
    "Cannot export OSP because referenced drawing files are missing: {preview}"
)
OSP_EXPORTER_MESSAGE_CANNOT_EXPORT_OSP_BECAUSE_REFERENCED_DRAWING_AND_MORE = (
    "Cannot export OSP because referenced drawing files are missing: {preview}; and "
    "{more_count} more."
)
# Visualization, module visualization.exporters.pdf_exporter
PDF_EXPORTER_LABEL_TAKEOFF = "Takeoff"
PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING = (
    "The drawing file for page {page_name} is missing or no longer has that page. "
    "Check the page's drawing file, then try again."
)
PDF_EXPORTER_MESSAGE_THE_DRAWING_FOR_PAGE_HAS_NO_VISIBLE = (
    "The drawing for page {page_name} has no visible page area. Check the page's "
    "drawing file, then try again."
)
PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE = (
    "Page {page_name} has no valid size. Leave the page out of the export, then try "
    "again."
)
PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE = (
    "Pages {page_names} have no valid size. Leave these pages out of the export, then "
    "try again."
)
PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED = (
    "The overlay drawing for page {page_name} is missing or cannot be opened. Check "
    "the page's overlay file, then try again."
)
PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_VALID_SCALE = (
    "The overlay drawing for page {page_name} cannot be placed because the page has "
    "no valid scale. Use Show Original Image on that page or leave the page out of "
    "the export, then try again."
)
PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_SIZE = (
    "The overlay drawing for page {page_name} cannot be placed because it has an "
    "angle but no stored size. Use Reset Overlay Image on that page, then try again."
)
PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SIZE = (
    "The overlay on page {page_name} was left out of the PDF because it has no "
    "stored size. Use Reset Overlay Image on that page, then export again."
)
PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SCALE = (
    "The overlay on page {page_name} was left out of the PDF because the page has "
    "no valid scale. Use Set Scale on that page, then export again."
)
PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_STORED_ANGLE = (
    "The overlay on page {page_name} was left out of the PDF because its stored "
    "angle is not valid. Use Reset Overlay Image on that page, then export again."
)
PDF_EXPORTER_MESSAGE_PAGE_WAS_EXPORTED_AS_A_PICTURE_BECAUSE_OVERLAY = (
    "Page {page_name} was exported as a picture because its overlay could not be "
    "kept as lines and text, so it looks less sharp when zoomed and its text "
    "cannot be searched."
)
PDF_EXPORTER_MESSAGE_ONE_TAKEOFF_OR_ANNOTATION_ON_PAGE_WAS_LEFT_OUT = (
    "One takeoff or annotation on page {page_name} was left out of the PDF because "
    "its position or size is not valid."
)
PDF_EXPORTER_MESSAGE_TAKEOFFS_OR_ANNOTATIONS_ON_PAGE_WERE_LEFT_OUT = (
    "{mark_count} takeoffs or annotations on page {page_name} were left out of the "
    "PDF because their positions or sizes are not valid."
)
PDF_EXPORTER_MESSAGE_A_CUTOUT_ON_PAGE_WAS_LEFT_OUT = (
    "A cutout on page {page_name} was left out, so the area around it is shown larger "
    "than it is."
)
PDF_EXPORTER_MESSAGE_CUTOUTS_ON_PAGE_WERE_LEFT_OUT = (
    "{cutout_count} cutouts on page {page_name} were left out, so the areas around "
    "them are shown larger than they are."
)
PDF_EXPORTER_MESSAGE_SOME_CHARACTERS_ON_PAGE_WERE_DRAWN_AS = (
    'Some characters on page {page_name} are not in the PDF font and were drawn as "?".'
)
# Visualization, module visualization.renderers.threejs.threejs_renderer
THREEJS_RENDERER_TITLE_OST_TAKEOFF_3D_VISUALIZATION = "OST Takeoff 3D Visualization"
# Visualization, module visualization.renderers.threejs.hover_text
HOVER_TEXT_LABEL_ELEVATION_RANGE = "{low} to {high}"
# Components, module components.page_combo
PAGE_COMBO_LABEL_PAGES = "{page_count} pages"
# Handlers, module handlers.project_write_handler
PROJECT_WRITE_HANDLER_NAME_BIDS = "{bid_count} bids"
# Components, module components.color_button
COLOR_BUTTON_TITLE_SELECT_COLOR = "Select Color"
# Controllers, module controllers.menu_controller
MENU_CONTROLLER_ACTION_DELETE_PAGE = "Delete Page"
# Dialogs, module dialogs.job_statuses_dialog
JOB_STATUSES_DIALOG_TITLE_DELETE_JOB_STATUS = "Delete Job Status"
# Dialogs, module dialogs.payroll_class_dialog
PAYROLL_CLASS_DIALOG_TITLE_DELETE_PAY_CLASS = "Delete Pay Class"
PAYROLL_CLASS_DIALOG_LABEL_EMPLOYEES = "employees"
# Utils, module utils.dialog
UTILS_DIALOG_BUTTON_SELECT = "Select"
# Visualization, module visualization.renderers.threejs.mesh_processor
MESH_PROCESSOR_LABEL_ELEMENT = "Element {uid}"
# Visualization, module visualization.renderers.threejs.two_d_takeoff_processor
TWO_D_TAKEOFF_PROCESSOR_LABEL_TAKEOFF = "Takeoff {uid}"
# Visualization, module visualization.renderers.threejs.adapters.threejs_mesh_adapter
THREEJS_MESH_ADAPTER_LABEL_MESH = "Mesh"
# Log texts (developer log explanations, not shown to users)
BOOLEAN_OPERATIONS_LOG_BOOLEAN_OPERATIONS_FAILED_RETURNING_POSITIVE_MESHES = (
    "Boolean operations failed; returning positive meshes unchanged: {error}"
)
BOOLEAN_OPERATIONS_LOG_A_NEGATIVE_TAKEOFF_COULD_NOT_BE_CUT = (
    "A negative takeoff could not be cut from takeoff {uid}; its shape is not closed"
)
MESH_FACTORY_LOG_DROP_STUB_UNION_FAILED_FOR_TAKEOFF = (
    "Drop stub union failed for takeoff {uid}; keeping the wall mesh"
)
MESH_FACTORY_LOG_DROP_STUB_UNION_RAISED_FOR_TAKEOFF = (
    "Drop stub union raised for takeoff {uid}; keeping the wall mesh"
)
MESH_VIEW_LOG_TOWER_CRANE_COULD_NOT_BE_LAID = (
    "Tower crane {spec} could not be laid out; it is not shown"
)
MESH_VIEW_LOG_TOWER_CRANE_MODEL_COULD_NOT_BE = (
    "Tower crane model {model_id} could not be loaded; its cranes are not shown"
)
PAGE_LOADER_LOG_OVERLAY_RENDER_HAS_NO_VALID_CALIBRATED = (
    "Overlay render has no valid calibrated placement geometry."
)
PLAN_VIEW_ACTION_HANDLER_LOG_SQL_TAKEOFF_PLACEMENT_RETURNED_IDENTITIES_FOR = (
    "SQL takeoff placement returned {new_uid_count} identities for {spec_count} "
    "takeoffs."
)
TOWER_CRANE_SCENE_LOG_TOWER_CRANE_COULD_NOT_BE_LAID = (
    "Tower crane {spec} could not be laid out; the export omits it"
)
TOWER_CRANE_SCENE_LOG_TOWER_CRANE_KIT_IS_MISSING_OR = (
    "Tower crane kit {model_id} is missing or unreadable; the export omits its cranes"
)
UI_EVENT_COORDINATOR_LOG_DISCARDING_STALE_MESH_REPLAY_FOR_ACTIVE = (
    "Discarding stale mesh replay for {scene_identity}; active scene is "
    "{active_bid_ref}/{active_pages}"
)
UI_EVENT_COORDINATOR_LOG_THE_3D_VIEW_CAME_OUT = (
    "The 3D view came out empty although its scene has content; drawing it "
    "again: widget={widget} viewport={viewport} near={near:g} far={far:g} "
    "bounds={bounds_min}..{bounds_max} meshes={meshes} instances={instances} "
    "scene={scene} dirty={dirty} refreshing={refreshing} suspended={suspended} "
    "refresh_pending={refresh_pending} plan_visible={plan_visible} "
    "plan_upload_pending={plan_upload_pending} camera_finite={camera_finite}"
)
UI_EVENT_COORDINATOR_LOG_RESETTING_STALE_PLACEMENT_STATE_AFTER_PAGE = (
    "Resetting stale placement state after page change because plan view cursor is "
    "{cursor_mode!r}"
)
REMOTE_PLAN_UPDATE_PIPELINE_LOG_THE_PLAN_WILL_SHOW_A_DATABASE_CHANGE = (
    "The plan will show a database change when the edit on it ends."
)
