"""Bind plan aliases to point IDs and project them for the existing numeric solvers."""

from collections import Counter, defaultdict
from math import isfinite
import re

from geometry_validator.construction_solver import ConstructionSolver
from geometry_validator.geometry_model import object_points
from geometry_validator.geometry_registry import (
    POINT_FIELDS, NameManager, build_registry, constraint_refs, dependency_closure,
    map_refs, new_id, points_coincide, referenced_ids, related_objects, remap_geometry,
)
from .problem_context import ContextError, folded, named_triangle_references, point_candidates, requested_existing_points


_SHAPES = {
    "draw_polygon_2d", "draw_polygon_3d", "draw_cube", "draw_pyramid", "draw_prism",
    "draw_circle", "draw_ellipse", "draw_hyperbola", "draw_plane", "draw_line_plane",
    "draw_sphere", "draw_cylinder", "draw_cone",
}


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _strings(item)


def _declared(data, operation):
    declared = set(data.get("constructions") or {})
    declared.update(key for key in (data.get("coordinates") or {}) if key not in {"origin", "normal", "center"})
    if operation == "draw_point":
        declared.add(data["name"])
    return declared


def _aliases(data):
    names = set()
    for field, value in data.items():
        if field in POINT_FIELDS:
            names.update(_strings(value))
        elif field in {"constraints", "measurement_labels"} and isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    names.update(_aliases(item))
        elif field == "constructions" and isinstance(value, dict):
            for spec in value.values():
                if isinstance(spec, dict):
                    names.update(_aliases(spec))
    return names


def _apply_names(data, names, operation):
    result = remap_geometry(data, names)
    if operation == "draw_point" and data.get("name") in names:
        result["name"] = names[data["name"]]
    return result


def _selected_points(registry, scoped_objects):
    return {
        point_id
        for key in scoped_objects
        for point_id in registry["objects"][key]["point_ids"].values()
    }


def _candidate_ids(ref, registry, scoped_points):
    scoped = point_candidates(ref, registry, scoped_points)
    return scoped or point_candidates(ref, registry)


def prepare_geometry(ordered_tasks, state, scoped_objects):
    objects = state.get("canvas_objects") or {}
    registry = state.get("geometry_registry") or build_registry(objects)
    labels = {key: point["label"] for key, point in registry["points"].items()}
    names = NameManager()
    occupied = set(labels.values())
    context = state.get("_turn_context")
    question = context.question if context else ""
    text = folded(question)
    named_reuse = requested_existing_points(question)
    shared_intent = bool(named_reuse) or bool(re.search(
        r"\b(?:dung chung|dung lai (?:diem|dinh|canh)|chung (?:diem|dinh|canh)|qua (?:cac )?diem [a-z](?:[0-9]+)?|tu cac diem|lay [a-z](?:[0-9]+)? lam dinh)\b", text,
    )) and not re.search(r"\b(?:khong|tranh) (?:dung )?chung\b", text)
    allows_coincidence = bool(re.search(
        r"\b(?:trung voi|trung nhau|cung (?:vi tri|toa do)|chong len|tiep xuc tai)\b", text,
    )) and not re.search(r"\b(?:khong|tranh) (?:duoc )?(?:trung|chong)\b", text)
    # Labels in the position reference (such as ABC in "to the right of ABC")
    # identify the reference figure and are not names requested for new vertices.
    naming_question = re.split(
        r"\b(?:bên (?:phải|trái|cạnh)|kế bên|so với|ben (?:phai|trai|canh)|ke ben|so voi)\b",
        question, maxsplit=1, flags=re.I,
    )[0]
    user_named = set(re.findall(r"[A-Z](?:[0-9₀-₉]+|['′])?", "".join(
        re.findall(r"(?<!\w)[A-Z][A-Z0-9₀-₉'′]*(?!\w)", naming_question)
    )))
    visible_labels = {obj.get("label") for obj in objects.values()}
    inherited = {}
    occupied_positions = {tuple(point["coordinates"]) for point in registry["points"].values()}
    new_bindings = defaultdict(set)
    scoped_points = _selected_points(registry, scoped_objects)
    inferred_reuse = named_triangle_references(question, registry, scoped_points) if not named_reuse else {}
    bound_existing, used_points, relevant_objects = set(), set(), set(scoped_objects)

    for task_index, task in enumerate(ordered_tasks):
        data = task["input"]
        operation = task["operation"]
        for field in ("coordinates", "coordinate_control", "constructions"):
            if field in data and not isinstance(data[field], dict):
                raise ContextError(f"{field} phải là một ánh xạ có tên điểm.")
        if any(not isinstance(control, dict) for control in data.get("coordinate_control", {}).values()):
            raise ContextError("Thông tin điều khiển tọa độ của điểm phải là một object.")
        if operation == "remove_object":
            continue
        if operation == "draw_point" and not data.get("name"):
            coordinate_names = list(data.get("coordinates") or {})
            data["name"] = coordinate_names[0] if len(coordinate_names) == 1 else names.allocate(occupied)
            if "position" in data and not coordinate_names:
                data["coordinates"] = {data["name"]: data.pop("position")}
        if operation in {"draw_plane", "draw_line_plane", "draw_circle"} and not data.get("name"):
            data["name"] = names.allocate(visible_labels, "circle" if operation == "draw_circle" else "plane")
            visible_labels.add(data["name"])
        if operation == "draw_line" and not data.get("name") and "points" not in data:
            data["name"] = names.allocate(visible_labels, "line")
            visible_labels.add(data["name"])

        parents = [inherited[key] for key in task.get("depends_on", []) if key in inherited]
        aliases = defaultdict(set)
        for parent in parents:
            for name, point_id in parent.items():
                aliases[name].add(point_id)
        explicit = data.get("point_refs") or {}
        if not isinstance(explicit, dict) or any(not isinstance(name, str) or not isinstance(ref, str) for name, ref in explicit.items()):
            raise ContextError("point_refs phải ánh xạ ký hiệu điểm sang ID điểm.")
        binding = {}
        target_id = task.get("object_id") or data.get("object_id")
        if operation == "update_object":
            target = registry["objects"].get(target_id)
            if not target:
                raise ContextError("Đối tượng cập nhật không còn trên Canvas.")
            relevant_objects.add(target_id)
            binding.update(target["point_ids"])
            if "position" in data and objects[target_id].get("kind") == "point":
                data["coordinates"] = {objects[target_id]["label"]: data.pop("position")}
            task["_group_ids"] = target["group_ids"]
        else:
            task["_object_id"] = new_id("object")
            requested_groups = data.pop("group_ids", [])
            if not isinstance(requested_groups, list) or any(
                not isinstance(group, str) or group not in registry["groups"] for group in requested_groups
            ):
                raise ContextError("Nhóm hình được đề xuất không tồn tại.")
            task["_group_ids"] = list(dict.fromkeys([
                *requested_groups,
                *(group for parent in ordered_tasks if parent["id"] in task.get("depends_on", [])
                  for group in parent.get("_group_ids", [])),
            ]))
        independent = operation in _SHAPES and not data.get("fill_only") and not shared_intent
        if operation == "draw_line" and re.search(r"\b(?:ve|dung|tao) them doan\b", text):
            independent = True
        vertices = data.get("vertices") or []
        creates_polygon = operation in {"draw_polygon_2d", "draw_polygon_3d"} and not data.get("fill_only")
        requested_reuse = named_reuse or inferred_reuse.keys()
        uses_named_points = creates_polygon and bool(requested_reuse)
        separate_polygon = independent and creates_polygon and not uses_named_points
        if uses_named_points:
            independent = False
            explicit = {name: ref for name, ref in explicit.items() if name not in vertices}
            vertex_keys = {names.key(name): name for name in vertices}
            reused_groups = set()
            for requested in sorted(requested_reuse):
                vertex = vertex_keys.get(requested)
                if vertex is None:
                    variants = [
                        name for key, name in vertex_keys.items()
                        if re.fullmatch(rf"{re.escape(requested)}(?:_?new|_?[0-9]+)", key, re.I)
                    ]
                    if len(variants) != 1:
                        continue
                    vertex = variants[0]
                candidates = [inferred_reuse[requested]] if requested in inferred_reuse else _candidate_ids(
                    requested, registry, scoped_points,
                )
                if len(candidates) != 1:
                    raise ContextError(f"Hãy chọn hình chứa điểm {requested} đã có.")
                explicit[vertex] = candidates[0]
                reused_groups.update(registry["points"][candidates[0]]["group_ids"])
            task["_group_ids"] = [group for group in task["_group_ids"] if group not in reused_groups]
        if separate_polygon and explicit:
            explicit = dict(explicit)
            coordinates = data.setdefault("coordinates", {})
            for name in vertices:
                if (ref := explicit.pop(name, None)) is not None:
                    if ref not in registry["points"]:
                        raise ContextError(f"ID điểm {ref} không tồn tại.")
                    # Treat an unsolicited reuse proposal as a seed for a new vertex.
                    coordinates.setdefault(name, registry["points"][ref]["coordinates"])
        declared = _declared(data, operation)
        wanted = declared | _aliases(data) | explicit.keys()
        for name in sorted(wanted):
            point_id = binding.get(name)
            supplied = name in declared and _point_origin(
                question, name, data.get("coordinates", {}).get(name),
            ) in {"problem_given", "user_created"}
            if name in explicit:
                ref = explicit[name]
                if ref not in registry["points"]:
                    raise ContextError(f"ID điểm {ref} không tồn tại.")
                if scoped_points and ref not in scoped_points and ref not in question:
                    raise ContextError(f"Điểm {name} nằm ngoài hình đang dùng. Hãy chọn hình chứa điểm đó.")
                if operation == "update_object" and point_id != ref:
                    raise ContextError(f"Điểm {name} không thuộc đối tượng đang chỉnh sửa.")
                point_id = ref
            if point_id is None and name in aliases:
                candidates = aliases[name]
                if len(candidates) != 1:
                    raise ContextError(f"Nhiều điểm {name} trong các task phụ thuộc. Hãy chỉ rõ điểm.")
                point_id = next(iter(candidates))
            if point_id is None and operation == "update_object" and name in declared:
                candidates = _candidate_ids(name, registry, scoped_points)
                if len(candidates) == 1:
                    point_id = candidates[0]
                else:
                    raise ContextError(f"Điểm {name} không xác định trong phạm vi chỉnh sửa.")
            elif point_id is None and not independent and name in new_bindings and not (
                operation == "draw_point" and name == data.get("name")
            ):
                candidates = new_bindings[name]
                if len(candidates) > 1:
                    raise ContextError(f"Nhiều điểm mới mang tên {name}. Hãy chỉ rõ task phụ thuộc.")
                point_id = next(iter(candidates))
            if point_id is None and not independent and not supplied and (name not in declared or operation != "draw_point"):
                candidates = _candidate_ids(name, registry, scoped_points)
                if len(candidates) > 1:
                    raise ContextError(f"Có nhiều điểm {name}. Hãy chọn hình hoặc chỉ rõ ID điểm.")
                if candidates:
                    point_id = candidates[0]
            if point_id is None and name in declared:
                point_id = new_id("pt")
                display = names.drawing_point_label(name, occupied, explicitly_named=name in user_named)
                labels[point_id] = display
                occupied.add(display)
                new_bindings[name].add(point_id)
            if point_id:
                binding[name] = point_id
        if operation == "draw_point":
            point_id = binding.get(data.get("name"))
            if point_id in registry["points"]:
                if point_id in objects:
                    raise ContextError("Điểm đã có trên Canvas. Hãy tham chiếu hoặc chỉnh sửa điểm đó.")
                # A standalone representation of an embedded point keeps the same identity.
                task["_object_id"] = point_id
            elif point_id:
                task["_object_id"] = point_id
                _place_free_point(data, question, occupied_positions)
        if not task["_group_ids"]:
            inherited_groups = list(dict.fromkeys(
                group for point_id in binding.values() if point_id in registry["points"]
                for group in registry["points"][point_id]["group_ids"]
            ))
            creates_shape = operation in _SHAPES and not data.get("fill_only")
            task["_group_ids"] = [new_id("group")] if creates_shape or independent or not inherited_groups else inherited_groups
        standalone_solid = independent and operation in {"draw_cube", "draw_pyramid", "draw_prism"}
        if (separate_polygon or standalone_solid) and not allows_coincidence:
            coordinates = data.get("coordinates", {})
            position = _position_signature(coordinates, vertices)
            protected = {
                name for name in vertices
                if _point_origin(question, name, coordinates.get(name)) != "illustration"
            }
            direction = "right" if "ben phai" in text else "left" if "ben trai" in text else None
            if position and not explicit and not parents and not data.get("constructions") and not protected and all(
                not control.get("fixed") and control.get("editable", True)
                for control in data.get("coordinate_control", {}).values()
            ) and not re.search(r"\b(?:goc toa do|truc|oxyz?)\b", text):
                occupied_here = {point for point in occupied_positions if len(point) == len(position[0])}
                if operation == "draw_cube":
                    # Keep later located figures in place when the cube's template starts at the same point.
                    for following in ordered_tasks[task_index + 1:]:
                        inputs = following["input"]
                        later_vertices = inputs.get("vertices") or []
                        if task["id"] in following.get("depends_on", []) or set(vertices).intersection(later_vertices):
                            continue
                        later = _position_signature(inputs.get("coordinates") or {}, later_vertices)
                        occupied_here.update(point for point in later or () if len(point) == len(position[0]))
                reference = {
                    tuple(registry["points"][key]["coordinates"])
                    for key in scoped_points if key in registry["points"]
                    and len(registry["points"][key]["coordinates"]) == len(position[0])
                } or occupied_here
                data["coordinates"] = _place_polygon(coordinates, position, occupied_here, reference, direction)
                position = _position_signature(data["coordinates"], vertices)
            if position:
                occupied_positions.update(position)
            if re.search(r"\b(?:them|doc lap|hinh moi|ben phai|ben trai|khac)\b", text):
                task["_separate_vertices"] = [binding[name] for name in vertices if name in binding and name not in protected]
        if creates_polygon and (shared_intent or uses_named_points) and not allows_coincidence and not parents:
            _place_anchored_polygon(data, vertices, binding, registry["points"], question, occupied_positions)
        task["_point_ids"] = binding
        inherited[task["id"]] = binding
        used_points.update(binding.values())
        bound_existing.update(set(binding.values()) & registry["points"].keys())
        relevant_objects.update(related_objects(registry, bound_existing))

    # Include stored constraints and their other endpoints only for a coordinate update.
    relevant_constraints = {}
    for task in ordered_tasks:
        if task["operation"] != "update_object":
            continue
        binding = task["_point_ids"]
        changed = {binding[name] for name in task["input"].get("coordinates", {}) if name in binding}
        affected = dependency_closure(registry["dependents"], changed)
        for key, constraint in (state.get("constraints") or {}).items():
            refs = referenced_ids(constraint.get("point_refs", {}), registry["points"])
            if refs & affected or not refs and set(constraint.get("object_ids", [])).intersection(relevant_objects):
                relevant_constraints[key] = constraint
                used_points.update(refs)
        used_points.update(affected)
        relevant_objects.update(related_objects(registry, used_points))

    # Point aliases are unique only in the numeric call. Display labels are restored on output.
    used_points.update(
        point_id for key in relevant_objects
        for point_id in registry["objects"][key]["point_ids"].values()
    )
    counts = Counter(labels[key] for key in used_points if key in labels)
    solver_aliases = {
        key: label if counts[label] == 1 else f"VM{index}"
        for index, (key, label) in enumerate(labels.items()) if key in used_points
    }
    if len(set(solver_aliases.values())) != len(solver_aliases):
        solver_aliases = {key: f"VM{index}" for index, key in enumerate(solver_aliases)}
    point_by_alias = {alias: key for key, alias in solver_aliases.items()}
    for task in ordered_tasks:
        if "_point_ids" not in task:
            continue
        binding = task["_point_ids"]
        aliases = {name: solver_aliases[key] for name, key in binding.items()}
        display_by_alias = {}
        for name, alias in aliases.items():
            if alias in display_by_alias:
                raise ContextError("Một phép dựng dùng hai ký hiệu cho cùng một điểm.")
            label = name if task["operation"] == "update_object" else labels[binding[name]]
            if label in display_by_alias.values():
                label = names.allocate(occupied | set(display_by_alias.values()))
            display_by_alias[alias] = label
        task["_solver_to_display"] = display_by_alias
        task["_point_ids"] = {label: point_by_alias[alias] for alias, label in display_by_alias.items()}
        if task["operation"].startswith("draw_"):
            controls = dict(task["input"].get("coordinate_control") or {})
            for name, point_id in binding.items():
                if point_id in registry["points"]:
                    continue
                coordinate = task["input"].get("coordinates", {}).get(name)
                old_control = controls.pop(f"point_{name}", controls.get(name, {}))
                origin = _point_origin(question, name, coordinate)
                controls[name] = {
                    **old_control, "source": "user" if origin in {"problem_given", "user_created"} else "llm",
                    "context_source": origin,
                }
            task["input"]["coordinate_control"] = controls
        task["input"] = _apply_names(task["input"], aliases, task["operation"])
        task["input"].pop("point_refs", None)

    solver_objects = {}
    for key in relevant_objects:
        if key not in objects:
            continue
        obj = objects[key]
        bindings = registry["objects"][key]["point_ids"]
        aliases = {name: solver_aliases[point_id] for name, point_id in bindings.items() if point_id in solver_aliases}
        solver_obj = remap_geometry(obj, aliases)
        if obj.get("kind") == "point":
            solver_obj["label"] = aliases.get(obj["label"], obj["label"])
        solver_objects[key] = solver_obj

    solver_constraints = {}
    for key, constraint in relevant_constraints.items():
        data = {field: value for field, value in constraint.items() if field != "point_refs"}
        data.update({field: map_refs(value, solver_aliases) for field, value in constraint.get("point_refs", {}).items()})
        solver_constraints[key] = data
    reverse_dependents = {
        solver_aliases[key]: [solver_aliases[child] for child in children if child in solver_aliases]
        for key, children in registry["dependents"].items() if key in solver_aliases
    }
    view = {
        **state,
        "canvas_objects": solver_objects,
        "coordinate_control": {
            solver_aliases[key]: registry["points"][key]["control"]
            for key in used_points.intersection(registry["points"]) if key in solver_aliases
        },
        "geometry_model": {"dependents": reverse_dependents},
        "constraints": solver_constraints,
    }
    return view, point_by_alias


def _place_free_point(data, question, occupied):
    name = data["name"]
    coordinates = data.get("coordinates", {})
    position = _position_signature(coordinates, [name])
    if not position:
        return
    point, = position
    control = (data.get("coordinate_control") or {}).get(
        name, (data.get("coordinate_control") or {}).get(f"point_{name}", {}),
    )
    # Preserve coordinates the user specified or a construction needs.
    if (
        not data.get("constructions") and not data.get("constraints")
        and not control.get("fixed") and control.get("editable", True)
        and re.fullmatch(r"(?:hay )?(?:ve|tao|them|dung|lay) (?:them )?(?:(?:mot|hai|ba|bon|cac) )?diem"
                         r"(?: [a-z](?:[0-9]+)?(?:\s*(?:,|va)\s*[a-z](?:[0-9]+)?)*)?"
                         r"(?: (?:moi|khac|bat ky|tren canvas))?[.! ]*",
                         folded(question).strip())
        and any(points_coincide(point, old) for old in occupied)
    ):
        for offset in range(1, len(occupied) + 2):
            candidate = (point[0] + offset, *point[1:])
            if not any(points_coincide(candidate, old) for old in occupied):
                coordinates[name] = list(candidate)
                point = candidate
                break
    occupied.add(point)


def _place_anchored_polygon(data, vertices, binding, existing, question, occupied):
    """Reflect an illustrative 2D polygon when this avoids a collision and keeps its shared vertices."""
    coordinates = data.get("coordinates", {})
    if data.get("constructions") or re.search(r"\b(?:phia tren|phia duoi|ben tren|ben duoi|goc toa do|truc|oxyz?)\b", folded(question)):
        return
    if _aliases({"constraints": data.get("constraints", [])}) - set(vertices):
        return
    shared = {name: existing[binding[name]]["coordinates"] for name in vertices if binding.get(name) in existing}
    movable = [name for name in vertices if name not in shared]
    positions = _position_signature(coordinates, movable)
    if (
        not shared or not positions or any(len(point) != 2 for point in (*positions, *shared.values()))
        or len({point[1] for point in shared.values()}) != 1
        or any(_point_origin(question, name, coordinates[name]) != "illustration" for name in movable)
        or any(control.get("fixed") or not control.get("editable", True)
               for control in (data.get("coordinate_control") or {}).values())
    ):
        return
    if not any(points_coincide(point, old) for point in positions for old in occupied):
        occupied.update(positions)
        return
    _, anchor_y = next(iter(shared.values()))
    reflected = {name: [coordinates[name][0], 2 * anchor_y - coordinates[name][1]] for name in movable}
    if not any(points_coincide(point, old) for point in reflected.values() for old in occupied):
        coordinates.update(reflected)
        occupied.update(map(tuple, reflected.values()))


def _place_polygon(coordinates, position, occupied, reference, direction):
    """Shift a purely illustrative polygon without changing its edge lengths."""
    left = min(point[0] for point in position)
    right = max(point[0] for point in position)
    offset = 0
    if direction == "right" and reference and left <= max(point[0] for point in reference):
        offset = max(point[0] for point in reference) - left + 1
    elif direction == "left" and reference and right >= min(point[0] for point in reference):
        offset = min(point[0] for point in reference) - right - 1
    if any(points_coincide((point[0] + offset, *point[1:]), old) for point in position for old in occupied):
        if direction == "left":
            offset = min(point[0] for point in occupied) - right - 1
        else:
            offset = max(point[0] for point in occupied) - left + 1
    if not offset:
        return coordinates
    return {name: [point[0] + offset, *point[1:]] for name, point in coordinates.items()}


def _position_signature(coordinates, vertices):
    if not isinstance(vertices, (list, dict)) or not vertices:
        return None
    try:
        values = [tuple(coordinates[name]) for name in vertices]
        if all(
            len(point) in {2, 3}
            and all(type(value) in {int, float} and isfinite(value) for value in point)
            for point in values
        ):
            return tuple(sorted(values))
    except (KeyError, TypeError):
        pass
    return None


def _point_origin(question, label, coordinates):
    if not coordinates:
        return "illustration"
    matches = re.finditer(rf"(?<!\w){re.escape(label)}\s*\(([-+0-9.,; ]+)\)", question)
    for match in matches:
        values = re.split(r"\s*[;,]\s*", match[1])
        try:
            if list(map(float, values)) == list(coordinates):
                prefix = folded(question[:match.start()])
                return "problem_given" if re.search(r"\b(?:cho|biet|gia thiet)\b", prefix) else "user_created"
        except ValueError:
            continue
    return "illustration"


def restore_geometry(ordered_tasks, point_by_alias, state, solver_view, final_coords):
    objects = state.get("canvas_objects") or {}
    planned_objects = {
        name: task["_object_id"] for task in ordered_tasks
        if task["operation"] in {"draw_plane", "draw_line_plane"}
        for name in (task["input"].get("name"), task["id"])
    }
    existing_planes = defaultdict(list)
    for key, obj in objects.items():
        if obj.get("kind") == "plane":
            existing_planes[obj.get("label")].append(key)
    registry = state.get("geometry_registry") or build_registry(objects)
    for task in ordered_tasks:
        if "_solver_to_display" not in task:
            continue
        separate_ids = set(task.get("_separate_vertices", []))
        if separate_ids and any(
            points_coincide(coords, point["coordinates"])
            for alias, coords in final_coords.items() if point_by_alias.get(alias) in separate_ids
            for point in registry["points"].values()
        ):
            raise ContextError("Một đỉnh mới trùng vị trí với điểm đã có. Hãy chỉ rõ yêu cầu dùng chung hoặc vị trí của hình mới.")
        aliases = task.pop("_solver_to_display")
        task["_coordinate_updates"] = {}
        if task["operation"] == "update_object":
            updated = {
                point_by_alias[alias] for alias in task["input"].get("coordinates", {}) if alias in point_by_alias
            }
            for entry in task.get("_state_validation", []):
                updated.update(referenced_ids(
                    constraint_refs(entry["constraint"], point_by_alias), registry["points"],
                ))
            task["_coordinate_updates"] = {
                key: final_coords[alias] for alias, key in point_by_alias.items()
                if key in updated and alias in final_coords
            }
        construction_refs = {}
        for alias, spec in task.get("_construction_specs", {}).items():
            if alias not in point_by_alias:
                continue
            bound = remap_geometry(spec, point_by_alias)
            params = dict(bound.get("params", {}))
            raw_dependencies = spec.get("depends_on", [])
            plane = params.get("plane")
            if spec.get("construct") == "plane_perpendicular_foot" and len(raw_dependencies) == 2:
                plane = plane or raw_dependencies[1]
                raw_dependencies = raw_dependencies[:1]
            if isinstance(plane, str):
                plane = plane.strip().strip("()").strip()
            if plane in planned_objects:
                params["plane"] = planned_objects[plane]
            elif len(existing_planes.get(plane, ())) == 1:
                params["plane"] = existing_planes[plane][0]
            bound["params"] = params
            bound["depends_on"] = [
                point_by_alias.get(name, name)
                for dependency in raw_dependencies
                for name in ConstructionSolver._expand_dependency(
                    dependency, final_coords, {}, solver_view["canvas_objects"],
                )
            ]
            construction_refs[point_by_alias[alias]] = bound
        task["_construction_refs"] = construction_refs
        task["input"] = _apply_names(task["input"], aliases, task["operation"])
        if task.get("_construction_specs"):
            task["_construction_specs"] = remap_geometry(
                {"constructions": task["_construction_specs"]}, aliases,
            )["constructions"]
        for entry in [*task.get("_validation", []), *task.get("_state_validation", [])]:
            constraint = entry["constraint"]
            entry["point_refs"] = constraint_refs(constraint, point_by_alias)
            entry["constraint"] = remap_geometry(constraint, aliases)
            entry["provenance"] = constraint.get("provenance") or _constraint_origin(
                entry["constraint"], state["_turn_context"].question,
            )


def _constraint_origin(constraint, question):
    pair = constraint.get("segment") or constraint.get("points")
    if constraint.get("type") in {"segment_length", "distance", "point_distance", "distance_between_points"} and (
        isinstance(pair, list) and len(pair) == 2 and all(isinstance(label, str) for label in pair)
    ):
        names = rf"(?:{re.escape(''.join(pair))}|{re.escape(''.join(pair[::-1]))})"
        match = re.search(rf"(?<!\w){names}\s*=\s*([0-9]+(?:[.,][0-9]+)?)(?![0-9])", question)
        expected = constraint.get("length", constraint.get("distance", constraint.get("value")))
        if match:
            try:
                if float(match[1].replace(",", ".")) == float(expected):
                    return "problem_given"
            except (TypeError, ValueError):
                pass
    return "planner_proposed"
