"""Stable identities and the adapter for Canvas payloads that still use point labels."""

from collections import defaultdict
from copy import deepcopy
from math import dist
import re
from string import ascii_uppercase
from unicodedata import normalize
from uuid import NAMESPACE_URL, uuid4, uuid5

from .geometry_model import object_points

POINT_FIELDS = frozenset({
    "points", "point", "vertices", "vertex_order", "vertex_names", "point_names",
    "line", "line_1", "line_2", "plane", "plane_1", "plane_2", "segment",
    "segment_1", "segment_2", "right_angle_at", "apex", "apex_name", "base_order",
    "tangent_at", "circle", "center", "center_point", "center_name",
    "point_on_circle", "point_on_circumference", "radius_point", "vertex", "through",
    "perpendicular_to", "depends_on", "dependencies", "edge", "base_edge", "start", "end",
})


def new_id(kind):
    return f"{kind}_{uuid4().hex}"


def legacy_id(kind, object_id, name=""):
    return f"{kind}_{uuid5(NAMESPACE_URL, f'visualmath/{kind}/{object_id}/{name}').hex}"


class NameManager:
    _subscripts = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")

    @staticmethod
    def clean(label):
        if not isinstance(label, str) or not label.strip() or any(ord(c) < 32 for c in label):
            raise ValueError("Ký hiệu phải là chuỗi khác rỗng và không chứa ký tự điều khiển.")
        return label.strip()

    @staticmethod
    def key(label):
        return normalize("NFKC", label).translate(str.maketrans({"′": "'", "’": "'", "`": "'"}))

    def allocate(self, occupied, kind="point"):
        keys = {self.key(label) for label in occupied if isinstance(label, str)}
        if kind != "point":
            prefix = {"line": "d", "plane": "P", "circle": "C"}.get(kind, kind)
            number = 1
            while f"{prefix}{number}" in keys:
                number += 1
            return f"{prefix}{str(number).translate(self._subscripts)}"
        index = 0
        while True:
            cycle, position = divmod(index, len(ascii_uppercase))
            label = ascii_uppercase[position] + (str(cycle).translate(self._subscripts) if cycle else "")
            if self.key(label) not in keys:
                return label
            index += 1

    def drawing_point_label(self, proposed, occupied, *, explicitly_named=False):
        keys = {self.key(label) for label in occupied}
        label = self.key(proposed)
        temporary = re.fullmatch(r"([A-Z])(?:[0-9]+)?[_-]?new(?:[_-]?[0-9]+)?", label, re.I)
        if not temporary and explicitly_named:
            return proposed
        if not temporary and label not in keys:
            return label
        base = temporary[1].upper() if temporary else label[0]
        if base not in ascii_uppercase:
            return self.key(self.allocate(occupied))
        number = 1
        while f"{base}{number}" in keys:
            number += 1
        return f"{base}{number}"

    def require_available(self, label, occupied):
        label = self.clean(label)
        if any(self.key(other) == self.key(label) for other in occupied if isinstance(other, str)):
            raise ValueError(f"Ký hiệu {label} đã được dùng trong phạm vi này.")
        return label


def map_refs(value, names):
    if isinstance(value, str):
        return names.get(value, value)
    if isinstance(value, (list, tuple)):
        return [map_refs(item, names) for item in value]
    return value


def remap_geometry(data, names):
    """Translate only fields whose schema can contain point references."""
    result = {}
    for key, value in data.items():
        if key in ("coordinates", "vertices", "coordinate_control", "constructions", "reference_points") and isinstance(value, dict):
            mapped = {}
            for name, item in value.items():
                target = names.get(name, name)
                if key == "coordinate_control" and name.startswith("point_"):
                    target = "point_" + names.get(name[6:], name[6:])
                mapped[target] = remap_geometry(item, names) if key == "constructions" and isinstance(item, dict) else item
            result[key] = mapped
        elif key in POINT_FIELDS:
            result[key] = map_refs(value, names)
        elif key in ("constraints", "measurement_labels", "sketch_measurements", "edges", "faces", "segments") and isinstance(value, list):
            result[key] = [
                remap_geometry(item, names) if isinstance(item, dict) else map_refs(item, names)
                for item in value
            ]
        elif key == "params" and isinstance(value, dict):
            result[key] = remap_geometry(value, names)
        else:
            result[key] = value
    return result


def provenance(control, *, legacy=False):
    if (control or {}).get("context_source"):
        return control["context_source"]
    source = (control or {}).get("origin_source") or (control or {}).get("source")
    return {"user": "user_created", "problem": "problem_given", "construction": "derived"}.get(
        source, "unknown" if legacy else "illustration",
    )


def build_registry(objects, previous=None):
    """Adapt older data without mutating it or equating explicitly identified points."""
    objects = {key: obj for key, obj in objects.items() if isinstance(obj, dict)}
    point_data = {key: object_points(obj) for key, obj in objects.items()}
    previous = previous or {}
    bindings = defaultdict(dict)
    legacy_points = defaultdict(set)
    for key, obj in objects.items():
        explicit = obj.get("point_ids")
        if isinstance(explicit, dict):
            bindings[key].update(explicit)
        elif obj.get("kind") == "point" and obj.get("label") in point_data[key]:
            name = obj["label"]
            bindings[key][name] = key
            legacy_points[name, tuple(point_data[key][name])].add(key)

    legacy_embedded = {}
    legacy_shape_points = defaultdict(set)
    for key, obj in objects.items():
        if obj.get("point_ids") or obj.get("kind") not in {"polygon", "cube", "pyramid", "prism"}:
            continue
        old = previous.get("objects", {}).get(key, {}).get("point_ids", {})
        for name, position in point_data[key].items():
            entry = name, tuple(position)
            standalone = legacy_points[entry]
            point_id = next(iter(standalone)) if len(standalone) == 1 else old.get(name, legacy_id("pt", key, name))
            bindings[key][name] = point_id
            legacy_shape_points[entry].add(point_id)

    for key, obj in objects.items():
        for name, position in point_data[key].items():
            if name in bindings[key]:
                continue
            entry = name, tuple(position)
            standalone = legacy_points[entry]
            old = previous.get("objects", {}).get(key, {}).get("point_ids", {})
            if len(standalone) == 1:
                bindings[key][name] = next(iter(standalone))
            elif name in old:
                bindings[key][name] = old[name]
            elif len(legacy_shape_points[entry]) == 1:
                bindings[key][name] = next(iter(legacy_shape_points[entry]))
            elif not standalone and not legacy_shape_points[entry] and not obj.get("point_ids"):
                bindings[key][name] = legacy_embedded.setdefault(entry, legacy_id("pt", key, name))
            else:
                bindings[key][name] = legacy_id("pt", key, name)

    points, groups, index, edges = {}, {}, {}, {}
    for key, obj in objects.items():
        group_ids = list(dict.fromkeys(obj.get("group_ids") or [legacy_id("group", key)]))
        index[key] = {
            "point_ids": dict(bindings[key]), "group_ids": group_ids,
            "kind": obj.get("kind"), "label": obj.get("label"), "dimension": obj.get("dimension"),
            "edge_ids": [],
        }
        for group_id in group_ids:
            group = groups.setdefault(group_id, {"object_ids": [], "point_ids": [], "edge_ids": []})
            group["object_ids"].append(key)
            group["point_ids"] = list(dict.fromkeys([*group["point_ids"], *bindings[key].values()]))
        for name, coords in point_data[key].items():
            point_id = bindings[key][name]
            controls = obj.get("coordinate_control") or {}
            control = controls.get(name, controls.get(f"point_{name}", {}))
            entry = points.setdefault(point_id, {
                "label": name, "coordinates": coords, "object_ids": [], "group_ids": [],
                "provenance": provenance(control, legacy=not obj.get("point_ids")), "control": control,
            })
            if key == point_id and obj.get("kind") == "point":
                entry.update(label=name, coordinates=coords, control=control,
                             provenance=provenance(control, legacy=not obj.get("point_ids")))
            if key not in entry["object_ids"]:
                entry["object_ids"].append(key)
            entry["group_ids"] = list(dict.fromkeys([*entry["group_ids"], *group_ids]))

    for object_id, obj in objects.items():
        entry = index[object_id]
        local = entry["point_ids"]
        edge_names = [
            (edge.get("start"), edge.get("end")) for edge in obj.get("edges", [])
            if isinstance(edge, dict)
        ]
        if obj.get("kind") in {"line", "segment"} and obj.get("extent") not in {"infinite", "ray"}:
            names = obj.get("point_names", [])
            if len(names) == 2:
                edge_names.append(tuple(names))
        for start, end in edge_names:
            if start == end or start not in local or end not in local or local[start] == local[end]:
                continue
            a, b = sorted((local[start], local[end]))
            edge_id = legacy_id("edge", a, b)
            edge = edges.setdefault(edge_id, {"point_ids": [a, b], "object_ids": [], "group_ids": []})
            if object_id not in edge["object_ids"]:
                edge["object_ids"].append(object_id)
                entry["edge_ids"].append(edge_id)
            for group_id in entry["group_ids"]:
                if group_id not in edge["group_ids"]:
                    edge["group_ids"].append(group_id)
                    groups[group_id]["edge_ids"].append(edge_id)

    by_label = defaultdict(list)
    for point_id, point in points.items():
        by_label[point["label"]].append(point_id)
    constructions, dependents, construction_objects = {}, defaultdict(list), {}
    for key, obj in objects.items():
        specs = obj.get("construction_refs")
        if not isinstance(specs, dict):
            local = {
                **{label: ids[0] for label, ids in by_label.items() if len(ids) == 1},
                **bindings[key],
            }
            specs = {
                local[name]: remap_geometry(spec, local)
                for name, spec in (obj.get("constructions") or {}).items()
                if name in local and isinstance(spec, dict)
            }
        for point_id, spec in specs.items():
            if point_id not in points:
                continue
            constructions[point_id] = spec
            points[point_id]["provenance"] = "derived"
            construction_objects[point_id] = key
            for ref in spec.get("depends_on", []):
                dependents[ref].append(point_id)
            plane = spec.get("params", {}).get("plane")
            if isinstance(plane, str):
                dependents[plane].append(point_id)

    return {
        "points": points, "objects": index, "groups": groups, "edges": edges, "constructions": constructions,
        "dependents": dict(dependents), "construction_objects": construction_objects,
        "point_labels": dict(by_label),
    }


def constraint_refs(constraint, bindings):
    return {
        field: map_refs(value, bindings)
        for field, value in constraint.items()
        if field in POINT_FIELDS and referenced_ids(value, bindings)
    }


def referenced_ids(value, valid_ids):
    if isinstance(value, str):
        return {value} if value in valid_ids else set()
    if isinstance(value, (list, tuple)):
        return set().union(*(referenced_ids(item, valid_ids) for item in value))
    if isinstance(value, dict):
        return referenced_ids(list(value.values()), valid_ids)
    return set()


def dependency_closure(dependents, roots):
    found = set(roots)
    pending = list(roots)
    while pending:
        for target in dependents.get(pending.pop(), ()):
            if target not in found:
                found.add(target)
                pending.append(target)
    return found


def related_objects(registry, point_ids):
    return {
        object_id
        for point_id in point_ids
        for object_id in registry["points"].get(point_id, {}).get("object_ids", [])
    }



def points_coincide(a, b):
    return len(a) == len(b) and dist(a, b) <= 1e-6


def new_point_collision(before, after):
    """Find a collision caused by this operation, tolerating unchanged legacy data."""
    for point_id, point in after.items():
        previous = before.get(point_id)
        if previous and previous["coordinates"] == point["coordinates"] and previous["label"] == point["label"]:
            continue
        label = NameManager.key(point["label"])
        for other_id, other in after.items():
            if point_id != other_id and label != NameManager.key(other["label"]) and points_coincide(
                point["coordinates"], other["coordinates"],
            ):
                return point["label"], other["label"]
    return None


def measure_canvas_object(obj, metric):
    if metric == "length":
        points = obj.get("points")
        if obj.get("kind") in {"line", "segment"} and obj.get("extent", "segment") == "segment" and len(points or []) == 2:
            return dist(*points)
        raise ValueError("Hãy chọn một đoạn thẳng để đo độ dài.")
    vertices = obj.get("vertex_order") or obj.get("vertices")
    points = object_points(obj)
    if obj.get("kind") != "polygon" or not vertices or len(vertices) < 3:
        raise ValueError("Hãy chọn một đa giác có đủ đỉnh để đo.")
    coords = [points[name] for name in vertices]
    pairs = list(zip(coords, [*coords[1:], coords[0]]))
    if metric == "perimeter":
        return sum(dist(a, b) for a, b in pairs)
    if metric == "area" and all(len(point) == 2 for point in coords):
        return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2
    raise ValueError("Hiện có thể đo diện tích đa giác 2D hoặc chu vi đa giác.")


def propagate_coordinates(objects, registry, changed, solver):
    """Evaluate constructions by ID and project the resulting coordinates to Canvas objects."""
    from .geometry_model import apply_point_coordinates

    affected = dependency_closure(registry["dependents"], set(changed) | related_objects(registry, changed))
    specs = {
        key: spec for key, spec in registry["constructions"].items() if key in affected
    }
    values = dict(changed)
    if specs:
        numeric_objects = {
            key: remap_geometry(obj, registry["objects"][key]["point_ids"])
            for key, obj in objects.items() if key in registry["objects"]
        }
        base = {
            key: changed.get(key, point["coordinates"])
            for key, point in registry["points"].items() if key not in specs
        }
        result = solver.solve({"coordinates": base, "constructions": specs, "canvas_objects": numeric_objects})
        if not result["success"]:
            raise ValueError("Không thể cập nhật phép dựng: " + "; ".join(result.get("errors", [])))
        values.update(result["computed_points"])
    updates = {}
    for key in sorted(related_objects(registry, values)):
        local = {
            name: values[point_id] for name, point_id in registry["objects"][key]["point_ids"].items()
            if point_id in values
        }
        if local:
            updated = deepcopy(objects[key])
            if apply_point_coordinates(updated, local):
                updates[key] = updated
    return updates
