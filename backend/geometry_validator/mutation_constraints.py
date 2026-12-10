"""Numeric constraints for Canvas mutations. No model-backed validation."""
from math import isfinite

import numpy as np

from .constraint_dispatcher import ConstraintDispatcher
from .geometry_tool_math import EPS, GeometryCommandError, polygon, validate_cube_vertices

CHECKER = ConstraintDispatcher()
ON_OBJECT = {"create_point_on_object", "create_point_on_circle"}


def hard(constraint):
    mode = constraint.get("enforcement")
    if mode is not None:
        return mode in {"hard", "user_given", "fixed"}
    return (constraint.get("provenance") in {"problem_given", "user_given"}
            or constraint.get("status") == "verified" and constraint.get("method") != "llm")


def bound(constraint):
    return {**constraint, **constraint.get("point_refs", {})}


def constrained_points(state):
    return set().union(*(CHECKER._required_point_names(bound(item), exact_ids=True)
                         for item in state["constraints"].values() if hard(item)))


def point_mode(state, point_id, constrained=None):
    registry = state["geometry_registry"]
    point = registry["points"][point_id]
    control = point.get("control") or {}
    owners = [state["canvas_objects"][key] for key in point["object_ids"]]
    if control.get("fixed") or point.get("provenance") == "problem_given":
        return "fixed"
    for owner in owners:
        recipe = owner.get("geometry_command", {})
        if recipe.get("tool") == "create_segment_with_length" and recipe.get("lock_anchor") and recipe["points"] == [point_id]:
            return "fixed"
    obj = state["canvas_objects"].get(point_id, {})
    tool = obj.get("geometry_command", {}).get("tool")
    if tool in ON_OBJECT:
        return "on_object"
    if point_id in registry["constructions"] or (tool and tool != "create_point"):
        return "derived"
    for owner in owners:
        if point_id in owner.get("generated_point_ids", []):
            recipe = owner.get("geometry_command", {})
            tool = recipe.get("tool")
            if tool == "create_cube" and len(recipe["points"]) == 1:
                return "constrained"
            return "constrained" if tool in {"create_segment_with_length", "create_square"} else "derived"
    if control.get("editable") is False:
        return "fixed"
    if point_id in (constrained_points(state) if constrained is None else constrained):
        return "constrained"
    return "free"


def enforce_mutation(before, state):
    previous = before["geometry_registry"]["points"]
    points = state["geometry_registry"]["points"]
    changed = {key for key in previous.keys() & points.keys()
               if previous[key]["coordinates"] != points[key]["coordinates"]}
    coordinates = {key: p["coordinates"] for key, p in points.items()}
    constrained = constrained_points(before)
    for key in changed:
        if point_mode(before, key, constrained) == "fixed":
            raise GeometryCommandError("fixed_point", f"Điểm {previous[key]['label']} có tọa độ cố định.")
        position = coordinates[key]
        if len(position) != len(previous[key]["coordinates"]) or not all(isfinite(n) for n in position):
            raise GeometryCommandError("invalid_input", "Tọa độ phải hữu hạn và giữ nguyên số chiều.")

    affected_objects = {key for point_id in changed for key in points[point_id]["object_ids"]}
    for key in affected_objects:
        obj = state["canvas_objects"][key]
        if obj["kind"] == "cube":
            validate_cube_vertices(obj)
        if obj["kind"] != "polygon" or obj.get("geometry_command") or key not in before["canvas_objects"]:
            continue
        bindings = state["geometry_registry"]["objects"][key]["point_ids"]
        order = obj.get("vertex_order") or obj.get("vertices") or []
        if len(order) >= 3 and all(name in bindings for name in order):
            polygon([np.array(coordinates[bindings[name]]) for name in order])

    for key, constraint in list(state["constraints"].items()):
        old = before["constraints"].get(key)
        own_length_edit = (old is not None and old.get("source") == constraint.get("source") == "geometry_mutation"
                           and old["type"] == constraint["type"] == "segment_length"
                           and old["object_ids"] == constraint["object_ids"]
                           and set(old["segment"]) == set(constraint["segment"]))
        source = old if old is not None and hard(old) and not own_length_edit else constraint
        candidate = bound(source)
        refs = CHECKER._required_point_names(candidate, exact_ids=True)
        if old is not None and set(source.get("object_ids", ())) - state["canvas_objects"].keys():
            state["constraints"].pop(key)
            continue
        if old is not None and refs.intersection(previous.keys() - points.keys()):
            state["constraints"].pop(key)
            continue
        owners = set(source.get("object_ids", ()))
        changed_owners = any(before["canvas_objects"].get(obj) != state["canvas_objects"].get(obj)
                             for obj in owners)
        if not (changed.intersection(refs) or changed_owners or old is None
                or own_length_edit and old != constraint):
            continue
        if not hard(source):
            if old is not None and constraint == old:
                constraint.update(status="pending", method=None, checked_revision=None)
            continue
        result = CHECKER.validate(candidate, coordinates, allow_llm=False, exact_ids=True)
        if result["status"] != "verified":
            raise GeometryCommandError("constraint_violation",
                                       f"Ràng buộc {source.get('type')}: {result['reason']}")
        state["constraints"][key] = {
            **source, "status": "verified", "method": "python", "checked_revision": state["canvas_revision"],
        }


def project_constraints(state, point_id, requested):
    """Project a single movable point. Unsupported constraints still guard commit."""
    points = state["geometry_registry"]["points"]
    coordinates = {key: np.array(value["coordinates"]) for key, value in points.items()}
    target = np.array(requested)
    relations = []
    for item in state["constraints"].values():
        if not hard(item):
            continue
        constraint = bound(item)
        refs = CHECKER._required_point_names(constraint, exact_ids=True)
        if point_id not in refs or refs - coordinates.keys():
            continue
        kind = constraint["type"]
        if kind == "segment_length":
            ends = constraint.get("segment", constraint.get("points", ()))
            raw_length = constraint.get("length", constraint.get("value", constraint.get("distance")))
            if (not isinstance(ends, (list, tuple)) or len(ends) != 2
                    or not isinstance(raw_length, (float, int)) or isinstance(raw_length, bool)):
                continue
            a, b = ends
            center = coordinates[b if a == point_id else a]
            relations.append(("radius", center, float(raw_length)))
        elif kind in {"point_on_line", "point_on_segment"} and constraint.get("point") == point_id:
            refs = constraint.get("line" if kind == "point_on_line" else "segment", ())
            if not isinstance(refs, (list, tuple)) or len(refs) != 2:
                continue
            a, b = (coordinates[ref] for ref in refs)
            direction = b - a
            length = np.linalg.norm(direction)
            if length > EPS:
                relations.append(("line" if kind == "point_on_line" else "segment", a,
                                  direction / length if kind == "point_on_line" else direction))
        elif kind in {"parallel_lines", "perpendicular_lines", "right_triangle"}:
            if kind == "right_triangle":
                vertex = constraint.get("right_angle_at")
                ends = [ref for ref in constraint.get("points", ()) if ref != vertex]
                if len(ends) != 2 or vertex not in coordinates:
                    continue
                lines = [[vertex, ends[0]], [vertex, ends[1]]]
            else:
                lines = [constraint.get("line_1", ()), constraint.get("line_2", ())]
            first, second = lines
            if len(first) != 2 or len(second) != 2:
                continue
            if point_id in first and point_id in second:
                if kind != "parallel_lines":
                    ends = [coordinates[ref] for line in lines for ref in line if ref != point_id]
                    relations.append(("radius", (ends[0] + ends[1]) / 2,
                                      np.linalg.norm(ends[1] - ends[0]) / 2))
                continue
            moving, fixed = (first, second) if point_id in first else (second, first)
            anchor = coordinates[next(ref for ref in moving if ref != point_id)]
            direction = coordinates[fixed[1]] - coordinates[fixed[0]]
            length = np.linalg.norm(direction)
            if length > EPS:
                relations.append(("line" if kind == "parallel_lines" else "plane",
                                  anchor, direction / length))
    if not relations:
        return requested

    projected = target
    # Alternate simple orthogonal projections for intersecting constraints.
    # The numeric validator is authoritative if convergence is impossible.
    for _ in range(32 if len(relations) > 1 else 1):
        previous = projected
        for mode, center, parameter in relations:
            offset = projected - center
            if mode == "radius":
                length = np.linalg.norm(offset)
                if length <= EPS:
                    raise GeometryCommandError("degenerate_geometry", "Vị trí kéo trùng tâm của quỹ tích.")
                projected = center + offset * (parameter / length)
            elif mode == "line":
                projected = center + (offset @ parameter) * parameter
            elif mode == "segment":
                t = float(np.clip((offset @ parameter) / (parameter @ parameter), 0, 1))
                projected = center + t * parameter
            else:
                projected = projected - (offset @ parameter) * parameter
        if np.linalg.norm(projected - previous) <= EPS:
            break
    return projected.tolist()
