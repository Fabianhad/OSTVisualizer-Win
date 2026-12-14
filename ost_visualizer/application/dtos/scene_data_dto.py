from typing import TypedDict


class SceneCameraConfig(TypedDict):
    position: list[float]
    target: list[float]


class SceneBoundsConfig(TypedDict):
    min: list[float]
    max: list[float]


class SceneDisplayModesConfig(TypedDict):
    synced: bool
    mode_3d: str
    mode_2d: str


class SceneViewOptionsConfig(TypedDict):
    edges: bool
    tower_crane: bool


class SceneTowerCranePlacement(TypedDict):
    position: list[float]
    rotation_y: float
    tint: list[float]
    takeoff_uid: str
    condition_uid: str
    layer_uid: str
    area_uid: str
    page_uid: str
    layout: int
    hover: str


class SceneTowerCraneLayout(TypedDict):
    kit: int
    parts: list[str]
    matrices: list[float]


class SceneTowerCraneKit(TypedDict):
    model: str
    model_base64: str
    credit: dict[str, str]
    parts_without_edges: list[str]


class SceneTowerCranes(TypedDict):
    kits: list[SceneTowerCraneKit]
    units_per_metre: float
    layouts: list[SceneTowerCraneLayout]
    placements: list[SceneTowerCranePlacement]
    render_bounds: SceneBoundsConfig


class SceneGeometryEntry(TypedDict):
    vertices: list[float]
    normals: list[float]
    indices: list[int]
    color: list[float]
    opacity: float
    name: str
    visible: bool
    takeoff_uid: str
    page_uid: str
    condition_uid: str
    area_uid: str
    layer_uid: str
    cdn_type_uid: str
    cdn_type_name: str
    hover: str
    hover_bottom: str
    hover_top: str


class SceneLayerEntry(TypedDict):
    uid: str
    name: str
    visible: bool
    sequence: int


class SceneConditionEntry(TypedDict):
    uid: str
    name: str
    layer_uid: str
    visible: bool
    cdn_type_uid: str
    cdn_type_name: str
    color: str
    ref_no: int


class SceneAreaEntry(TypedDict):
    uid: str
    name: str
    visible: bool
    sequence: int


class ScenePageImageLayer(TypedDict):
    uid: str
    name: str
    visible: bool


class ScenePdfDocumentEntry(TypedDict):
    uid: str
    data_base64: str


class _ScenePagePlaneEntry(TypedDict, total=False):
    plane_x: float
    plane_y: float
    plane_z: float
    plane_width: float
    plane_height: float
    plane_flip_u: bool
    plane_flip_v: bool


class ScenePageEntry(_ScenePagePlaneEntry):
    uid: str
    label: str
    name: str
    sheet_no: str
    sequence: int
    width: float
    height: float
    page_width: float
    page_height: float
    image_layer_uid: str
    visible: bool
    pdf_document_uid: str
    pdf_page_index: int


class SceneTakeoff2DEntry(TypedDict):
    takeoff_uid: str
    page_uid: str
    condition_uid: str
    area_uid: str
    layer_uid: str
    name: str
    visible: bool
    kind: str
    color: str
    opacity: float
    rings: list[list[list[float]]]
    is_negative: bool


class SceneElevationCalloutEntry(TypedDict):
    page_uid: str
    condition_uid: str
    area_uid: str
    layer_uid: str
    x: float
    y: float
    lines: list[str]
    color: str


class _OptionalSceneData(TypedDict, total=False):
    layers: list[SceneLayerEntry]
    conditions: list[SceneConditionEntry]
    areas: list[SceneAreaEntry]
    page_image_layer: ScenePageImageLayer
    pages: list[ScenePageEntry]
    active_page_uid: str
    selected_page_uids: list[str]
    pdf_documents: list[ScenePdfDocumentEntry]
    takeoffs_2d: list[SceneTakeoff2DEntry]
    elevation_callouts: list[SceneElevationCalloutEntry]
    display_modes: SceneDisplayModesConfig
    subtitle: str
    view_options: SceneViewOptionsConfig
    tower_cranes: SceneTowerCranes


class SceneData(_OptionalSceneData):
    title: str
    geometries: list[SceneGeometryEntry]
    camera: SceneCameraConfig
    bounds: SceneBoundsConfig
