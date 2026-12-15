import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _expected_valid_oval_geometry() -> AssertionError:
    return AssertionError("Expected valid oval geometry")


class _ColorService:
    @staticmethod
    def hex_to_rgb_int(color):
        color = color.lstrip("#")
        return [int(color[index : index + 2], 16) for index in (0, 2, 4)]


def _page_info(**overrides):
    result = {
        "scale_factor1": 1.0,
        "scale_factor2": 72.0,
        "rotation": 0,
        "flip_x": False,
        "flip_y": False,
        "width": 500.0,
        "height": 400.0,
        "view_scale": 1.0,
    }
    result.update(overrides)
    return result


def _rotated_oval_position(cx, cy, width, height, rotation_deg):
    rotation = math.radians(rotation_deg)
    cos_r = math.cos(rotation)
    sin_r = math.sin(rotation)
    position = []
    for dx, dy in ((-width / 2.0, -height / 2.0), (width / 2.0, height / 2.0)):
        position.extend([cx + dx * cos_r - dy * sin_r, cy + dx * sin_r + dy * cos_r])
    position.append(rotation)
    return position


def _oval_axis_points(annotation):
    geometry = annotation.get_oval_geometry_ost()
    if geometry is None:
        raise _expected_valid_oval_geometry()
    center_x, center_y, radius_x, radius_y, rotation = geometry
    cos_r = math.cos(rotation)
    sin_r = math.sin(rotation)
    return [
        center_x,
        center_y,
        center_x + radius_x * cos_r,
        center_y + radius_x * sin_r,
        center_x - radius_y * sin_r,
        center_y + radius_y * cos_r,
    ]
