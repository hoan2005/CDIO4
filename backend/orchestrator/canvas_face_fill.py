"""Resolve a standalone request to fill a named triangle on the 3D canvas."""

import re
import unicodedata

from geometry_validator.geometry_model import object_points


_COLORS = {
    "vang nhat": ("#FDE68A", "vàng nhạt"),
    "vang": ("#FACC15", "vàng"),
    "xanh duong nhat": ("#BFDBFE", "xanh dương nhạt"),
    "xanh la nhat": ("#BBF7D0", "xanh lá nhạt"),
    "do nhat": ("#FECACA", "đỏ nhạt"),
}
_COLOR = "|".join(_COLORS) + r"|#[0-9a-f]{6}|#[0-9a-f]{3}"
_POINT = r"[a-z](?:\d+|')?"
_FACE = (
    r"(?:tam giac?|mat(?: phang)?(?: tam giac?)?)\s+"
    rf"\(?(?P<a>{_POINT})[\s,]*(?P<b>{_POINT})[\s,]*(?P<c>{_POINT})\)?"
)
_COMMANDS = (
    re.compile(rf"(?:hay )?to (?:mau )?(?P<color>{_COLOR}) (?:cho )?{_FACE}[.!]?"),
    re.compile(rf"(?:hay )?to (?:mau )?{_FACE} (?:bang )?(?:mau )?(?P<color>{_COLOR})[.!]?"),
)
_PRIMES = str.maketrans({"\x60": "'", "’": "'", "′": "'", "´": "'"})


def plan_triangle_fill(message: str, state: dict) -> dict | None:
    text = unicodedata.normalize("NFD", message.casefold().translate(_PRIMES))
    text = " ".join("".join(char for char in text if not unicodedata.combining(char)).split())
    match = next((result for pattern in _COMMANDS if (result := pattern.fullmatch(text))), None)
    if match is None:
        return None

    objects = state.get("canvas_objects") or {}
    spatial = {
        object_id: obj for object_id, obj in objects.items()
        if isinstance(obj, dict) and obj.get("dimension") == "3d"
    }
    if not spatial and objects:
        return None

    points = {}
    for obj in spatial.values():
        for name, position in object_points(obj).items():
            if len(position) == 3:
                points.setdefault(name.casefold().translate(_PRIMES), (name, position))

    requested = match.group("a", "b", "c")
    label = "".join(requested).upper()
    names, coordinates = [], {}
    for key in requested:
        alias = key
        if key.endswith("'"):
            alias = key[:-1] + "1"
        elif len(key) == 2 and key.endswith("1"):
            alias = key[:-1] + "'"
        if point := points.get(key) or points.get(alias):
            name, position = point
            names.append(name)
            coordinates[name] = position

    matching_faces = [
        object_id for object_id, obj in spatial.items()
        if obj.get("kind") == "polygon"
        and set(obj.get("vertex_order") or obj.get("vertices") or {}) == set(names)
    ]
    color_key = match["color"]
    color, color_name = _COLORS.get(color_key, (color_key, color_key))
    if len(coordinates) != 3:
        planar_names = {
            name.casefold().translate(_PRIMES)
            for obj in objects.values() if isinstance(obj, dict) and obj.get("dimension") == "2d"
            for name in object_points(obj)
        }
        if len(set(requested)) == 3 and set(requested) <= planar_names:
            return None
        operation, data = "clarify", {}
        note = f"Mình cần ba đỉnh phân biệt của tam giác {label} trên canvas 3D để tô mặt."
    elif len(matching_faces) > 1:
        operation, data = "clarify", {}
        note = f"Canvas có nhiều mặt trùng với tam giác {label}. Bạn muốn tô mặt nào?"
    elif matching_faces:
        operation = "update_object"
        data = {"object_id": matching_faces[0], "style": {"fill_color": color}}
        note = ""
    else:
        operation = "draw_polygon_3d"
        data = {
            "label": label, "vertices": names, "coordinates": coordinates,
            "fill_color": color, "fill_only": True,
        }
        note = ""

    return {
        "problem_type": "geometry",
        "domains": ["geometry"],
        "needs_visual": True,
        "visual_dimension": "3d",
        "needs_symbolic_compute": False,
        "needs_object_reference": True,
        "ambiguous": operation == "clarify",
        "tasks": [{"id": "fill_triangle", "domain": "geometry", "operation": operation, "input": data}],
        "notes": [note] if note else [],
        "_canvas_confirmation": f"Mình đã tô màu {color_name} cho mặt tam giác {label}.",
    }
