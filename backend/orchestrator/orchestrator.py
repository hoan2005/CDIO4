"""Orchestrator: convert a user request and current state into an execution plan."""

from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional

from math_engine.draw.Common import clean_vertex_names, positive_number
from task_domains import EXECUTION_DOMAINS, normalize_domain

from .canvas_face_fill import plan_triangle_fill
from .llm_client import LLMClient, LLMClientError
from .planning_skills import (
    CALCULATION_SKILLS,
    CLASSIFIER_PROMPT,
    build_planner_prompt,
    match_planning_skills,
    validate_skill_selection,
)
from .prompt import build_orchestrator_user_prompt
from .problem_context import (
    ContextError, plan_adjustable_square_pyramid, plan_circle_tangent, plan_cube_diagonals,
    plan_explicit_segment, plan_fixed_segment, plan_horizontal_projection, plan_intersecting_lines, plan_quadrilateral,
    plan_triangle_altitudes, point_candidates,
    retrieve_context, scoped_context,
)
from geometry_validator.geometry_registry import NameManager, build_registry
from geometry_validator.geometry_commands import GeometryCommandError, validate_commands
from .square_pyramid_volume import plan_square_pyramid_volume


logger = logging.getLogger(__name__)


ALLOWED_OPERATIONS = {
    "answer",
    "draw_point",
    "draw_line",
    "draw_function",
    "draw_area_between",
    "draw_cylinder",
    "draw_histogram",
    "draw_cube",
    "draw_prism",
    "draw_pyramid",
    "draw_line_plane",
    "draw_polygon_2d",
    "draw_polygon_3d",
    "draw_angle",
    "draw_equal_segments",
    "draw_ellipse",
    "draw_hyperbola",
    "draw_circle",
    "draw_sphere",
    "draw_cone",
    "draw_plane",
    "update_object",
    "remove_object",
    "rename_object",
    "select_object",
    "measure_object",
    "reference_object",
    "clarify"
}

ALLOWED_DIMENSIONS = {"2d", "3d", None}
ALLOWED_PROBLEM_TYPES = {
    "geometry", "algebra", "calculus", "probability", "statistics", "other", "ambiguous"
}
OBJECT_INTENTS = {"update_object", "remove_object", "rename_object", "select_object", "measure_object", "reference_object"}
CANVAS_OPERATIONS = ALLOWED_OPERATIONS - {"answer", "clarify", "select_object", "measure_object", "reference_object"}
ANSWER_REQUEST_PATTERN = re.compile(
    r"\b(?:tính|giải|giải thích|chứng minh|tìm|xác định|rút gọn|tính toán|"
    r"nêu (?:công thức|quan hệ|định nghĩa)|"
    r"bao nhiêu|giá trị|answer|solve|calculate|compute|prove|find)\b",
    re.IGNORECASE,
)
COMPUTE_REQUEST_PATTERN = re.compile(r"\b(?:tính(?!\s+chất\b)|rút gọn|calculate|compute)\b", re.IGNORECASE)
_CHOICE_MARKER = re.compile(r"(?<!\w)([A-D])[.)]")
_QUIZ_CUE = re.compile(r"\b(?:câu\s+\d+|trắc nghiệm|chọn đáp án|(?:phát biểu|khẳng định|công thức) nào)\b", re.I)


class PlanValidationError(ValueError):
    """Raised when the generated plan does not follow the expected contract."""


def _reference_key(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFD", value.casefold())
    normalized = "".join(char for char in normalized if unicodedata.category(char) != "Mn")
    normalized = re.sub(r"[^a-z0-9']+", " ", normalized)
    ignored = {
        "diem", "duong", "thang", "doan", "hinh", "tam", "giac",
        "mat", "phang", "doi", "tuong", "vua", "ve", "moi", "tao",
    }
    return " ".join(word for word in normalized.split() if word not in ignored)


def _resolve_object_reference(reference: Any, message: str, state: Dict[str, Any]) -> tuple[str | None, list[str]]:
    objects = state.get("canvas_objects") or {}
    if not isinstance(objects, dict) or not objects:
        return None, []

    ref = reference if isinstance(reference, str) else ""
    raw_context = unicodedata.normalize("NFD", f"{ref} {message}".casefold())
    raw_context = "".join(char for char in raw_context if unicodedata.category(char) != "Mn")
    recent_pattern = r"\b(vua ve|moi ve|vua tao|moi tao|hinh nay|duong nay|diem nay|doi tuong nay|no|do|ay|it|that|this|last|previous)\b"
    latest_reference = re.search(recent_pattern, raw_context)
    focus_id = state.get("focus_id")
    focus_object = objects.get(focus_id)
    expected_kind = (
        "point" if re.search(r"\bdiem\b", raw_context)
        else "line" if re.search(r"\bduong\b", raw_context)
        else None
    )
    focus_is_valid = (
        isinstance(focus_object, dict)
        and (expected_kind is None or focus_object.get("kind") == expected_kind)
    )

    if ref in objects:
        return ref, []

    key = _reference_key(ref)

    kind_filter = None
    raw_ref = unicodedata.normalize("NFD", ref.casefold())
    raw_ref = "".join(char for char in raw_ref if unicodedata.category(char) != "Mn")
    explicit_recent_reference = re.search(recent_pattern, raw_ref)
    if re.search(r"\bduong tron\b", raw_ref):
        kind_filter = {"circle"}
    elif re.search(r"\bdiem\b", raw_ref):
        kind_filter = {"point"}
    elif re.search(r"\bduong\b", raw_ref):
        kind_filter = {"line"}
    elif re.search(r"\bmat phang\b", raw_ref):
        kind_filter = {"plane"}
    elif re.search(r"\btam giac\b|\bda giac\b", raw_ref):
        kind_filter = {"polygon"}

    matches = []
    if key:
        for object_id, obj in objects.items():
            if not isinstance(obj, dict):
                continue
            if kind_filter and obj.get("kind") not in kind_filter:
                continue
            aliases = [object_id, obj.get("id"), obj.get("label"), obj.get("name")]
            point_names = obj.get("point_names")
            if isinstance(point_names, (list, tuple)):
                aliases.append("".join(str(name) for name in point_names))
            vertices = obj.get("vertex_order") or obj.get("vertices")
            if isinstance(vertices, (list, tuple)):
                aliases.append("".join(str(name) for name in vertices))
            elif isinstance(vertices, dict):
                aliases.append("".join(str(name) for name in vertices))
            if any(_reference_key(alias) == key for alias in aliases if alias is not None):
                matches.append(object_id)
        if len(matches) == 1:
            return matches[0], []

    if latest_reference and focus_is_valid and (not key or explicit_recent_reference):
        return focus_id, []
    return None, matches


def resolve_plan_references(
    plan: Dict[str, Any],
    user_message: str,
    state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve unambiguous update/delete targets; never guess between canvas objects."""
    state = state or {}
    updated = deepcopy(plan)
    unresolved = []
    for task in updated.get("tasks", []):
        if task.get("operation") not in OBJECT_INTENTS:
            continue
        task_input = task.setdefault("input", {})
        if task["operation"] == "update_object" and "label" in task_input:
            fields = set(task_input) - {"object_id", "target_id", "target_ref", "label"}
            if fields:
                unresolved.append((task_input.get("object_id"), []))
                continue
            task["operation"] = "rename_object"
        reference = (
            task.get("object_id")
            or task_input.get("object_id")
            or task_input.get("target_id")
            or task_input.get("target_ref")
            or updated.get("target_ref")
        )
        resolved, candidates = _resolve_object_reference(reference, user_message, state)
        context = state.get("_turn_context")
        registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects") or {})
        if not resolved and isinstance(reference, str) and task["operation"] in {"rename_object", "remove_object", "reference_object", "update_object"}:
            point_ids = point_candidates(reference.removeprefix("điểm "), registry)
            if len(point_ids) == 1:
                resolved = point_ids[0]
            elif point_ids:
                candidates = point_ids
        if context:
            targets = context.target_object_ids
            if candidates:
                matches = [key for key in targets if key in candidates]
                if not matches and task["operation"] in {"rename_object", "remove_object", "reference_object", "update_object"}:
                    scoped_points = {
                        point_id for key in targets
                        for point_id in registry["objects"].get(key, {}).get("point_ids", {}).values()
                    }
                    matches = [key for key in candidates if key in scoped_points]
                if len(matches) == 1:
                    resolved = matches[0]
            if not reference and not resolved and len(targets) == 1:
                resolved = targets[0]
            if task["operation"] in {"measure_object", "select_object", "reference_object"} and resolved and targets and (
                resolved not in targets and not any(
                    resolved in registry["objects"].get(key, {}).get("point_ids", {}).values() for key in targets
                )
            ):
                resolved = None
        if resolved and task["operation"] == "update_object" and resolved not in registry["objects"]:
            point = registry["points"].get(resolved)
            coords = task_input.get("position")
            if point and coords is not None and not (set(task_input) - {"object_id", "target_id", "target_ref", "position", "coordinate_control"}):
                owners = [key for key in point["object_ids"] if not context or key in context.target_object_ids]
                owners = owners or point["object_ids"]
                resolved = next(iter(owners), None)
                task_input["coordinates"] = {point["label"]: task_input.pop("position")}
        if resolved:
            task["object_id"] = resolved
            task_input["object_id"] = resolved
        else:
            unresolved.append((reference, candidates))

    if unresolved:
        labels = []
        objects = state.get("canvas_objects") or {}
        for object_id, obj in objects.items():
            if isinstance(obj, dict):
                labels.append(f"{obj.get('label', obj.get('kind', 'đối tượng'))} ({object_id})")
        choices = ", ".join(labels[:8]) or "canvas hiện đang trống"
        updated["ambiguous"] = True
        updated["notes"] = [
            f"Mình chưa xác định chắc chắn đối tượng cần thao tác. Bạn muốn chọn đối tượng nào? Hiện có: {choices}."
        ]
        updated["tasks"] = [{
            "id": "clarify_target",
            "domain": "other",
            "operation": "clarify",
            "depends_on": [],
            "input": {},
        }]
    return updated


def resolve_answer_context(plan, question, state, context):
    if not plan.get("needs_object_reference") or any(
        task.get("operation") != "answer" for task in plan.get("tasks", [])
    ):
        return
    reference = plan.get("target_ref")
    if not reference:
        if not context.target_object_ids:
            raise ContextError("Hãy chọn hình cần dùng để trả lời.")
        return
    resolved, _ = _resolve_object_reference(reference, question, state)
    if resolved not in context.target_object_ids:
        if resolved is None and len(context.target_object_ids) == 1:
            _, candidates = _resolve_object_reference(reference, question, state)
            if context.target_object_ids[0] in candidates:
                return
        raise ContextError("Tham chiếu của lời giải chưa khớp hình đã chọn. Hãy chỉ rõ hình cần dùng.")


def ensure_answer_task(plan: Dict[str, Any], user_message: str) -> Dict[str, Any]:
    """Keep an explicit answer task when a visual request also asks for a solution."""
    tasks = plan.get("tasks")
    if not isinstance(tasks, list):
        return plan
    has_canvas_task = any(
        isinstance(task, dict) and isinstance(task.get("operation"), str)
        and task["operation"] in CANVAS_OPERATIONS
        for task in tasks
    )
    has_answer_task = any(
        isinstance(task, dict) and task.get("operation") == "answer"
        for task in tasks
    )
    if not has_canvas_task or not ANSWER_REQUEST_PATTERN.search(user_message):
        return plan

    updated = dict(plan)
    if COMPUTE_REQUEST_PATTERN.search(user_message):
        updated["needs_symbolic_compute"] = True
    if has_answer_task:
        return updated
    updated_tasks = list(tasks)
    task_ids = {
        task.get("id") for task in updated_tasks
        if isinstance(task, dict) and isinstance(task.get("id"), str)
    }
    task_id = "answer_required"
    suffix = 2
    while task_id in task_ids:
        task_id = f"answer_required_{suffix}"
        suffix += 1
    updated_tasks.append({
        "id": task_id,
        "domain": "other",
        "operation": "answer",
        "depends_on": [],
        "input": {"question": user_message},
    })
    updated["tasks"] = updated_tasks
    return updated


def is_multiple_choice(question: str) -> bool:
    markers = list(_CHOICE_MARKER.finditer(question))
    ends = [marker.start() for marker in markers[1:]] + [len(question)]
    choices = "".join(
        marker[1] for marker, end in zip(markers, ends)
        if question[marker.end():end].strip(" \t\r\n*_.\\")
    )
    return "ABCD" in choices or bool(_QUIZ_CUE.search(question) and len(set(choices)) >= 3)


def _quiz_plan(plan: dict, question: str, draw_tasks: list) -> dict:
    task_ids = {task.get("id") for task in draw_tasks if isinstance(task.get("id"), str)}
    answer_id = "answer_quiz"
    while answer_id in task_ids:
        answer_id += "_"
    return {
        **plan,
        "ambiguous": False,
        "needs_visual": bool(draw_tasks),
        "visual_dimension": plan.get("visual_dimension") if draw_tasks else None,
        "needs_symbolic_compute": bool(plan.get("needs_symbolic_compute") or COMPUTE_REQUEST_PATTERN.search(question)),
        "needs_object_reference": False,
        "target_ref": None,
        "tasks": [*draw_tasks, {"id": answer_id, "operation": "answer", "domain": "other",
                                "input": {"question": question}}],
        "notes": plan.get("notes", []) if draw_tasks and not plan.get("ambiguous") else [],
    }


_CUBE_VERTICES = ("A", "B", "C", "D", "A'", "B'", "C'", "D'")
_CUBE_VERTEX_OFFSETS = (
    (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
    (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
)
_SIMPLE_CUBE_REQUEST = re.compile(
    r"(?:hãy\s+)?vẽ\s+(?:cho\s+tôi\s+)?(?:một\s+)?hình\s+lập\s+phương"
    r"(?:\s+(?:có\s+)?cạnh\s*(?:dài\s*|bằng\s*|=\s*)?"
    r"([+-]?\d+(?:[.,]\d+)?)(?:\s*(mm|cm|dm|m))?)?\s*[.!]?",
    re.IGNORECASE,
)


def _normalize_cube_input(data: dict, question: str, occupied_names: set[str]) -> dict:
    """Expand a side-length-only cube before the geometry validator sees it."""
    match = _SIMPLE_CUBE_REQUEST.fullmatch(question.strip())
    if match:
        data = {"side_length": match[1] or 1}
    coordinates = data.get("coordinates")
    names = data.get("vertices")
    if isinstance(names, dict):
        if coordinates is None:
            coordinates = names
        names = list(names)
    if coordinates is not None and not isinstance(coordinates, dict):
        raise ValueError("Tọa độ hình lập phương phải là object theo tên đỉnh.")
    if not names and coordinates and len(coordinates) == 8:
        names = list(coordinates)
    if names:
        names = clean_vertex_names(names)
        if len(names) != 8:
            raise ValueError("Hình lập phương cần 8 tên đỉnh theo thứ tự hai mặt tương ứng.")

    # A complete coordinate plan, or one aligned with constructions/state, can
    # continue to the existing geometry pipeline with its original points.
    if names and (coordinates or data.get("constructions") or set(names) <= occupied_names):
        return {**data, "vertices": names, **({"coordinates": coordinates} if coordinates is not None else {})}
    if coordinates or data.get("constructions"):
        raise ValueError("Cần danh sách 8 đỉnh khi chỉ khai báo một phần tọa độ hoặc phép dựng.")

    side = next(
        (data[field] for field in ("side_length", "edge_length", "side", "length", "size")
         if data.get(field) is not None),
        None,
    )
    if side is None:
        raise ValueError("Hình lập phương cần độ dài cạnh hoặc tọa độ của 8 đỉnh.")
    if isinstance(side, str):
        try:
            side = float(side.replace(",", "."))
        except ValueError:
            raise ValueError("Độ dài cạnh hình lập phương phải là số.") from None
    try:
        side = positive_number(side, "Độ dài cạnh hình lập phương")
    except OverflowError:
        raise ValueError("Độ dài cạnh hình lập phương phải là số hữu hạn.") from None

    if not names:
        names = list(_CUBE_VERTICES)
        # Names not stated in the question should not alias points already on
        # the canvas. Leave named geometry and point-anchored metadata intact.
        point_metadata = ("constraints", "measurement_labels", "sketch_measurements", "coordinate_control")
        if not any(data.get(field) for field in point_metadata):
            suffix = 2
            while occupied_names.intersection(names):
                names = [f"{name[0]}{suffix}{name[1:]}" for name in _CUBE_VERTICES]
                suffix += 1

    coordinates = {
        name: [side * axis for axis in direction]
        for name, direction in zip(names, _CUBE_VERTEX_OFFSETS)
    }
    if match and match[1]:
        label = " ".join(part for part in match.groups() if part)
        data["measurement_labels"] = [{"kind": "length", "points": names[:2], "text": label}]
    return {**data, "vertices": names, "coordinates": coordinates, "side_length": side}


def _validate_solid_vertices(tasks, point_names):
    available = set(point_names or ())
    for task in tasks:
        data = task["input"]
        for field in ("coordinates", "constructions"):
            points = data.get(field)
            if isinstance(points, dict):
                available.update(name.removeprefix("point_") for name in points if isinstance(name, str))
    for task in tasks:
        if task["operation"] not in {"draw_cube", "draw_pyramid"}:
            continue
        data = task["input"]
        try:
            names = clean_vertex_names(data.get("vertices"))
            if task["operation"] == "draw_pyramid":
                base = clean_vertex_names(data.get("base_order"))
                apex = set(names) - set(base)
                if len(base) < 3 or not set(base) <= set(names) or len(apex) != 1:
                    raise ValueError("base_order phải liệt kê ít nhất ba đỉnh đáy và chừa đúng một đỉnh chóp.")
                apex_name = data.get("apex_name")
                if apex_name is not None and (not isinstance(apex_name, str) or apex_name not in apex):
                    raise ValueError("apex_name phải là đỉnh nằm ngoài base_order.")
            missing = set(names) - available
            if missing:
                raise ValueError(f"Thiếu tọa độ hoặc phép dựng cho các đỉnh {', '.join(sorted(missing))}.")
        except ValueError as exc:
            raise PlanValidationError(f"{task['id']}: {exc}") from exc


def _line_aliases(tasks, canvas_objects, available):
    def labels(value):
        if not isinstance(value, str) or not value.strip():
            return ()
        name = value.strip()
        short_name = re.fullmatch(r"(?:đường thẳng|tiếp tuyến)\s+([^\s]+)", name, re.IGNORECASE)
        return (name, short_name[1]) if short_name else (name,)

    def collect(entries):
        aliases = {}
        for names, points in entries:
            if not isinstance(points, (list, tuple)) or len(points) != 2:
                continue
            if not all(isinstance(name, str) and name in available for name in points) or points[0] == points[1]:
                continue
            pair = tuple(sorted(points))
            for value in names:
                for name in labels(value):
                    aliases.setdefault(name, set()).add(pair)
        return aliases

    saved = collect(
        ((object_id, obj.get("id"), obj.get("label")), obj.get("point_names"))
        for object_id, obj in (canvas_objects or {}).items()
        if isinstance(obj, dict) and obj.get("kind") == "line"
    )
    planned = collect(
        ((task["id"], task["input"].get("name")), task["input"].get("points"))
        for task in tasks if task["operation"] == "draw_line"
    )
    pending_names = {
        name for task in tasks if task["operation"] == "draw_line"
        for value in (task["id"], task["input"].get("name")) for name in labels(value)
    }
    return {**{name: value for name, value in saved.items() if name not in pending_names}, **planned}


def _resolve_line_points(value, aliases, available):
    parts = value if isinstance(value, (list, tuple)) else [value]
    if not all(isinstance(part, str) for part in parts):
        return value
    if len(parts) == 2 and all(part in available for part in parts):
        return value
    if len(parts) == 1:
        name = parts[0].strip()
        matches = aliases.get(name)
        if matches is not None and len(matches) == 1:
            return list(next(iter(matches)))
        if matches is None and len(name) == 2 and all(point in available for point in name):
            return list(name)
    if len(parts) == 2:
        for point, name in (parts, parts[::-1]):
            matches = aliases.get(name.strip(), set())
            if len(matches) == 1:
                pair = next(iter(matches))
                if point in pair:
                    return list(pair)
    return value


def _resolve_constraint_lines(constraint, aliases, available):
    if not isinstance(constraint, dict) or constraint.get("type") not in ("perpendicular_lines", "parallel_lines"):
        return constraint
    if "line_1" not in constraint and "line_2" not in constraint:
        points = constraint.get("points")
        if isinstance(points, list) and len(points) == 4:
            first = _resolve_line_points(points[:2], aliases, available)
            second = _resolve_line_points(points[2:], aliases, available)
            return {**constraint, "points": [*first, *second]}
    return {
        key: _resolve_line_points(value, aliases, available) if key in ("line_1", "line_2") else value
        for key, value in constraint.items()
    }


def _normalize_line_and_circle_tasks(tasks, point_names, dimension, canvas_objects=None):
    available = set(point_names or ())
    circles = {}
    circle_tasks = {}
    for task in tasks:
        data = task["input"]
        for field in ("coordinates", "constructions"):
            if isinstance(data.get(field), dict):
                available.update(name for name in data[field] if isinstance(name, str))
        if task["operation"] == "draw_circle" and isinstance(data.get("center"), str):
            name = data["center"]
            radius = data.get("radius")
            circle_tasks[task["id"]] = (name, radius)
            if name not in circles:
                circles[name] = radius
            elif circles[name] != radius:
                circles[name] = None

    aliases = _line_aliases(tasks, canvas_objects, available)
    for task in tasks:
        data = task["input"]
        if isinstance(data.get("constructions"), dict):
            data = {**data, "constructions": _normalize_circle_constructions(
                data["constructions"], task["depends_on"], circles, circle_tasks, available,
            )}
        constraints = data.get("constraints", [])
        if isinstance(constraints, list):
            normalized = []
            for constraint in constraints:
                if isinstance(constraint, dict) and constraint.get("type") == "point_on_circle":
                    center = constraint.get("center", constraint.get("circle"))
                    radius = constraint.get("radius")
                    if radius is None and isinstance(center, str):
                        radius = circles.get(center)
                    if isinstance(center, str) and radius is not None:
                        constraint = {**constraint, "type": "circle_radius", "center": center, "radius": radius}
                        constraint.pop("circle", None)
                normalized.append(_resolve_constraint_lines(constraint, aliases, available))
            if "constraints" in data:
                data = {**data, "constraints": normalized}
        if task["operation"] == "draw_line":
            try:
                if dimension != "3d":
                    if "perpendicular_to" in data:
                        data = {**data, "perpendicular_to": _resolve_line_points(data["perpendicular_to"], aliases, available)}
                    data = _normalize_perpendicular_line(data, available)
                elif "perpendicular_to" in data or "through" in data:
                    raise ValueError("Trong 3D cần hai điểm đã dựng, hoặc origin và direction.")
            except ValueError as exc:
                raise PlanValidationError(f"{task['id']}: {exc}") from exc
        task["input"] = data

    # Các đường được dựng theo quan hệ vuông góc chỉ có đủ hai điểm sau bước trên.
    aliases = _line_aliases(tasks, canvas_objects, available)
    for task in tasks:
        data = task["input"]
        constraints = data.get("constraints")
        if not isinstance(constraints, list):
            continue
        resolved = []
        for constraint in constraints:
            result = _resolve_constraint_lines(constraint, aliases, available)
            _validate_constraint_line_names(task["id"], result, available)
            if result not in resolved:
                resolved.append(result)
        task["input"] = {**data, "constraints": resolved}


def _validate_constraint_line_names(task_id, constraint, available):
    if not isinstance(constraint, dict) or constraint.get("type") not in ("perpendicular_lines", "parallel_lines"):
        return
    for field in ("line_1", "line_2"):
        if field not in constraint:
            continue
        points = constraint[field]
        if not isinstance(points, (list, tuple)) or len(points) != 2 or not all(isinstance(name, str) for name in points):
            raise PlanValidationError(f"{task_id}: {field} phải là hai điểm hoặc tên đường đã dựng có hai điểm xác định.")
        missing = [name for name in points if name not in available and name.removeprefix("point_") not in available]
        if missing:
            raise PlanValidationError(f"{task_id}: {field} chưa xác định được đường qua {', '.join(missing)}. Hãy dùng hai điểm có tọa độ hoặc phép dựng.")


def _normalize_circle_constructions(constructions, task_dependencies, circles, circle_tasks, available):
    normalized = dict(constructions)
    parent_circles = [circle_tasks[task_id] for task_id in task_dependencies if task_id in circle_tasks]
    for point, spec in constructions.items():
        if not isinstance(spec, dict) or spec.get("construct") != "circle_boundary":
            continue
        dependencies = spec.get("depends_on", [])
        params = spec.get("params", {})
        if not isinstance(dependencies, list) or not isinstance(params, dict):
            continue
        center = None
        radius = None
        if len(dependencies) == 1 and isinstance(dependencies[0], str):
            source = dependencies[0]
            if source in circle_tasks and source not in available:
                center, radius = circle_tasks[source]
            else:
                center = source
                matching = [value for name, value in parent_circles if name == center]
                radius = matching[0] if len(matching) == 1 else circles.get(center)
        elif not dependencies and len(parent_circles) == 1:
            center, radius = parent_circles[0]
        if center is not None:
            params = dict(params)
            if params.get("radius") is None and radius is not None:
                params["radius"] = radius
            normalized[point] = {**spec, "depends_on": [center], "params": params}
    return normalized


def _normalize_perpendicular_line(data, available):
    constraints = data.get("constraints", [])
    constructions = data.get("constructions", {})
    if not isinstance(constraints, list) or not isinstance(constructions, dict):
        return data
    if "perpendicular_to" in data or "through" in data:
        through = data.get("through")
        base = clean_vertex_names(data.get("perpendicular_to"))
        if any(field in data for field in ("points", "origin", "direction")):
            raise ValueError("Dùng through và perpendicular_to riêng cho đường vuông góc.")
        if data.get("extent", "infinite") != "infinite" or not isinstance(through, str) or len(base) != 2:
            raise ValueError("Đường vuông góc cần extent='infinite', through và hai điểm perpendicular_to.")
        if not {through, *base} <= available:
            raise ValueError("Cần tọa độ hoặc phép dựng cho điểm đi qua và hai điểm của đường tham chiếu.")
        index = 1
        while f"_direction_{index}" in available:
            index += 1
        endpoint = f"_direction_{index}"
        data = {key: value for key, value in data.items() if key not in {"through", "perpendicular_to"}}
        data = {**data, "points": [through, endpoint], "extent": "infinite"}
        constraints = [*constraints, {"type": "perpendicular_lines", "line_1": base, "line_2": data["points"]}]
    else:
        points = data.get("points")
        if "origin" in data or "direction" in data or not isinstance(points, list) or len(points) != 2:
            return data
        if not all(isinstance(name, str) for name in points):
            return data
        missing = set(points) - available
        if missing and data.get("extent", "segment") == "segment":
            raise ValueError(f"Đoạn thẳng thiếu tọa độ hoặc phép dựng cho {', '.join(sorted(missing))}.")
        if data.get("extent") != "infinite":
            return data
        if len(missing) != 1 or len(set(points)) != 2:
            return data
        endpoint, = missing
        through, = set(points) - missing
        bases = set()
        for constraint in constraints:
            if not isinstance(constraint, dict) or constraint.get("type") != "perpendicular_lines":
                continue
            line_1, line_2 = constraint.get("line_1"), constraint.get("line_2")
            for line, reference in ((line_1, line_2), (line_2, line_1)):
                name = data.get("name")
                names_line = name and line in (name, [name], [through, name], [name, through])
                if (line in (points, points[::-1]) or names_line) and isinstance(reference, list) and len(reference) == 2:
                    if all(isinstance(name, str) and name in available for name in reference) and reference[0] != reference[1]:
                        bases.add(tuple(sorted(reference)))
        if len(bases) != 1:
            raise ValueError(f"Đường thẳng thiếu tọa độ hoặc phép dựng cho {endpoint}.")
        base, = bases

    available.add(endpoint)
    return {
        **data, "name": data.get("name") or "d", "constraints": constraints,
        "constructions": {**constructions, endpoint: {
            "construct": "perpendicular_point", "depends_on": [*base, through], "params": {},
        }},
    }


def _add_right_angle_markers(tasks):
    marked_angles = set()
    for task in tasks:
        data = task["input"]
        points = data.get("points")
        if task["operation"] == "draw_angle" and data.get("right_angle") is True:
            if isinstance(points, list) and len(points) == 3 and all(isinstance(name, str) for name in points):
                marked_angles.add((points[1], frozenset((points[0], points[2]))))

    markers = []
    used_ids = {task["id"] for task in tasks}
    for task in tasks:
        data = task["input"]
        if task["operation"] != "draw_line" or data.get("mark_right_angle") is not True:
            continue
        points = data.get("points")
        if not isinstance(points, list) or len(points) != 2 or not all(isinstance(name, str) for name in points):
            continue
        constraints = data.get("constraints", [])
        if not isinstance(constraints, list):
            continue
        for constraint in constraints:
            if not isinstance(constraint, dict) or constraint.get("type") != "perpendicular_lines":
                continue
            first, second = constraint.get("line_1"), constraint.get("line_2")
            if second in (points, points[::-1]):
                first, second = second, first
            if first not in (points, points[::-1]) or not isinstance(second, list) or len(second) != 2:
                continue
            if not all(isinstance(name, str) for name in second):
                continue
            shared = set(points) & set(second)
            if len(shared) != 1 or len(set(points) | set(second)) != 3:
                continue
            vertex, = shared
            side, = set(second) - shared
            endpoint, = set(points) - shared
            key = (vertex, frozenset((side, endpoint)))
            if key in marked_angles:
                continue
            marked_angles.add(key)
            marker_id = f"{task['id']}_right_angle"
            while marker_id in used_ids:
                marker_id += "_"
            used_ids.add(marker_id)
            markers.append({
                "id": marker_id, "operation": "draw_angle", "domain": task["domain"],
                "depends_on": [task["id"]],
                "input": {
                    "points": [side, vertex, endpoint], "right_angle": True,
                    "label": f"Góc vuông tại {vertex}", "role": "auxiliary",
                },
            })
    tasks.extend(markers)


def validate_plan(plan: Dict[str, Any], *, user_message: str = "",
                  point_names: set[str] | None = None,
                  canvas_objects: Dict[str, Any] | None = None,
                  occupied_point_names: set[str] | None = None) -> Dict[str, Any]:
    """
    Validate and normalize the LLM plan before it reaches the execution controller.
    This validates the plan structure, not the mathematical correctness of constraints.
    """
    if not isinstance(plan, dict):
        raise PlanValidationError("Plan phải là một dictionary/JSON object.")

    if "geometry_commands" in plan:
        if plan.get("tasks") or plan.get("needs_symbolic_compute") or plan.get("ambiguous"):
            raise PlanValidationError("Construction Plan cần chứa riêng danh sách geometry_commands.")
        try:
            return {"geometry_commands": validate_commands(plan["geometry_commands"]), "tasks": []}
        except GeometryCommandError as exc:
            raise PlanValidationError(str(exc)) from exc

    problem_type = normalize_domain(plan.get("problem_type", "other"))
    if problem_type not in ALLOWED_PROBLEM_TYPES:
        problem_type = "other"

    dimension = plan.get("visual_dimension")
    if not isinstance(dimension, str) or dimension not in ALLOWED_DIMENSIONS:
        dimension = None

    tasks = plan.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise PlanValidationError("Plan phải có danh sách tasks không rỗng.")

    normalized_tasks: List[Dict[str, Any]] = []
    occupied_names = set(occupied_point_names if occupied_point_names is not None else point_names or ())
    name_manager = NameManager()
    seen_ids = set()

    for index, task in enumerate(tasks, start=1):
        if not isinstance(task, dict):
            raise PlanValidationError(f"Task thứ {index} phải là object.")

        task_id = task.get("id") or f"task_{index}"
        if not isinstance(task_id, str) or not task_id.strip():
            raise PlanValidationError(f"ID task thứ {index} không hợp lệ.")
        if task_id in seen_ids:
            raise PlanValidationError(f"Task ID bị trùng: {task_id}")
        seen_ids.add(task_id)

        operation = task.get("operation")
        if not isinstance(operation, str) or operation not in ALLOWED_OPERATIONS:
            raise PlanValidationError(
                f"Operation '{operation}' chưa được hỗ trợ. "
                f"Các operation hợp lệ: {sorted(ALLOWED_OPERATIONS)}"
            )

        depends_on = task.get("depends_on", [])
        if not isinstance(depends_on, list) or not all(
            isinstance(item, str) for item in depends_on
        ):
            raise PlanValidationError(
                f"depends_on của {task_id} phải là danh sách string."
            )

        task_input = task.get("input", {})
        if not isinstance(task_input, dict):
            raise PlanValidationError(f"input của {task_id} phải là object.")

        if operation in {"draw_polygon_2d", "draw_polygon_3d"} and "vertices" in task_input:
            vertices = task_input["vertices"]
            if not isinstance(vertices, list) or len(vertices) < 3:
                raise PlanValidationError(f"{task_id}: đa giác phải có ít nhất ba đỉnh.")
        if operation == "draw_cube":
            try:
                task_input = _normalize_cube_input(task_input, user_message, occupied_names)
            except ValueError as exc:
                raise PlanValidationError(f"{task_id}: {exc}") from exc
            occupied_names.update(task_input["vertices"])

        if operation == "draw_point":
            task_input = dict(task_input)
            if "coordinates" in task_input and not isinstance(task_input["coordinates"], dict):
                raise PlanValidationError(f"{task_id}: tọa độ phải là object theo tên điểm.")
            name = task_input.get("name")
            if not isinstance(name, str) or not name.strip():
                candidates = list(task_input.get("coordinates") or {})
                if len(candidates) == 1:
                    name = candidates[0]
                elif "position" in task_input:
                    name = name_manager.allocate(occupied_names)
                    task_input["coordinates"] = {name: task_input.pop("position")}
                else:
                    raise PlanValidationError(f"{task_id}: thiếu ký hiệu hoặc tọa độ để cấp tên điểm.")
                task_input["name"] = name
            occupied_names.add(name)
        if task.get("object_id") and operation in OBJECT_INTENTS:
            task_input = {**task_input, "object_id": task["object_id"]}

        if operation == "answer" and "math_context" in task_input:
            context = task_input["math_context"]
            if not isinstance(context, dict):
                raise PlanValidationError(f"{task_id}: math_context phải là object.")
            for field in ("givens", "variables", "conditions", "goals"):
                values = context.get(field)
                if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
                    raise PlanValidationError(f"{task_id}: math_context.{field} phải là danh sách chuỗi.")
                if field in {"givens", "goals"} and not values:
                    raise PlanValidationError(f"{task_id}: math_context.{field} cần ít nhất một mục.")

        domain = normalize_domain(task.get("domain", "other"))
        if operation.startswith("draw_"):
            if domain == "other":
                domain = {
                    "draw_function": "calculus", "draw_area_between": "calculus", "draw_histogram": "statistics",
                }.get(operation, "geometry")
            if domain not in EXECUTION_DOMAINS:
                raise PlanValidationError(f"{task_id}: domain chưa được hỗ trợ: {task.get('domain')!r}.")
        elif domain not in EXECUTION_DOMAINS:
            domain = "other"

        normalized_tasks.append({
            "id": task_id,
            "domain": domain,
            "operation": operation,
            "depends_on": depends_on,
            "input": task_input,
        })

    valid_ids = {task["id"] for task in normalized_tasks}
    for task in normalized_tasks:
        missing = set(task["depends_on"]) - valid_ids
        if missing:
            raise PlanValidationError(
                f"{task['id']} phụ thuộc vào task không tồn tại: {sorted(missing)}"
            )
        if task["id"] in task["depends_on"]:
            raise PlanValidationError(f"{task['id']} không thể phụ thuộc vào chính nó.")

    try:
        TopologicalSorter({task["id"]: task["depends_on"] for task in normalized_tasks}).prepare()
    except CycleError as exc:
        raise PlanValidationError("Các task phụ thuộc theo vòng. Hãy sửa depends_on.") from exc
    _validate_solid_vertices(normalized_tasks, point_names)
    _normalize_line_and_circle_tasks(normalized_tasks, point_names, dimension, canvas_objects)
    _add_right_angle_markers(normalized_tasks)

    needs_symbolic_compute = plan.get("needs_symbolic_compute", False)
    if not isinstance(needs_symbolic_compute, bool):
        raise PlanValidationError("needs_symbolic_compute phải là true hoặc false.")

    raw_domains = plan.get("domains", [])
    domains = dict.fromkeys(map(normalize_domain, raw_domains)) if isinstance(raw_domains, list) else {}
    # Keep the normalized schema stable for the downstream controller.
    result = {
        "problem_type": problem_type,
        "domains": [domain for domain in domains if domain in EXECUTION_DOMAINS or domain == "other"],
        "needs_visual": bool(plan.get("needs_visual", False)),
        "visual_dimension": dimension,
        "needs_symbolic_compute": needs_symbolic_compute,
        "needs_object_reference": bool(plan.get("needs_object_reference", False)),
        "target_ref": plan.get("target_ref"),
        "ambiguous": bool(plan.get("ambiguous", problem_type == "ambiguous")),
        "tasks": normalized_tasks,
        "notes": plan.get("notes", []),
    }
    if not isinstance(result["notes"], list):
        result["notes"] = []

    return result


class Orchestrator:
    """Select planning skills, then generate and validate the plan."""

    def __init__(self, llm_client: Optional[LLMClient] = None):
        self.llm_client = llm_client or LLMClient()

    def create_plan(
        self,
        user_message: str,
        state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not isinstance(user_message, str) or not user_message.strip():
            raise ValueError("user_message không được để trống.")

        if segment_plan := plan_explicit_segment(user_message):
            return validate_plan(segment_plan)

        state = state or {}
        construction = (
            plan_fixed_segment(user_message, state) or plan_quadrilateral(user_message, state)
            or plan_triangle_altitudes(user_message, state) or plan_circle_tangent(user_message, state)
            or plan_intersecting_lines(user_message, state) or plan_cube_diagonals(user_message, state)
            or plan_horizontal_projection(user_message, state) or plan_adjustable_square_pyramid(user_message, state)
        )
        if construction:
            plan = validate_plan(construction) if "geometry_commands" in construction else {"tasks": []}
            return {**plan, "_canvas_confirmation": construction["canvas_confirmation"]}
        if "_turn_context" not in state:
            try:
                state = {**state, "_turn_context": retrieve_context(user_message, state)}
            except ContextError as exc:
                return {"ambiguous": True, "tasks": [{"operation": "clarify"}], "notes": [str(exc)]}
        scope = scoped_context(state, state["_turn_context"])
        if face_plan := plan_triangle_fill(user_message, scope):
            normalized = validate_plan(face_plan)
            normalized["_canvas_confirmation"] = face_plan["_canvas_confirmation"]
            return normalized
        registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects") or {})
        occupied_point_names = set(registry["point_labels"])
        state_points = {point["label"] for point in scope["geometry_registry"]["points"].values()}
        sample_fields = {"function": {"points", "segments"}, "area_between": {"bands"}}
        canvas_objects = {
            object_id: {
                key: value for key, value in obj.items()
                if key not in sample_fields.get(obj.get("kind"), ())
            } if isinstance(obj, dict) else obj
            for object_id, obj in scope["canvas_objects"].items()
        }
        prompt = build_orchestrator_user_prompt(
            user_message=user_message.strip(),
            summary=scope["summary"],
            recent_turns=scope["recent_turns"],
            canvas_objects=canvas_objects,
            geometry_model=scope["geometry_registry"],
            problem_context=scope["problem_context"],
            constraints=scope["constraints"],
        )

        volume_scope = scope
        active = state.get("problem_context") or {}
        if active.get("question") == user_message:
            volume_scope = {
                "canvas_objects": {
                    key: obj for key, obj in (state.get("canvas_objects") or {}).items()
                    if key in active.get("target_object_ids", ())
                },
            }
        if volume_plan := plan_square_pyramid_volume(user_message, volume_scope, occupied_point_names if volume_scope is not scope else state_points):
            normalized = validate_plan(volume_plan, point_names=state_points)
            normalized["_local_answer"] = volume_plan["_local_answer"]
            return normalized

        simple_cube = _SIMPLE_CUBE_REQUEST.fullmatch(user_message.strip())
        multiple_choice = is_multiple_choice(user_message)

        def validate_selection(data):
            validate_skill_selection(data)
            return data

        try:
            selection = self.llm_client.generate_json(
                system_prompt=CLASSIFIER_PROMPT,
                user_prompt=prompt,
                temperature=0,
                stage="classify",
                validate=validate_selection,
            )
            selected = validate_skill_selection(selection)
        except (LLMClientError, ValueError):
            logger.info("Không nhận được phân loại Gemini hợp lệ, dùng quy tắc nhận diện cục bộ.")
            selected = match_planning_skills(user_message)
        if simple_cube:
            selected = ["cube"]

        def prepare(raw_plan):
            if multiple_choice:
                quiz = raw_plan if isinstance(raw_plan, dict) else {}
                tasks = quiz.get("tasks")
                draw_tasks = [
                    task for task in tasks
                    if isinstance(task, dict) and isinstance(task.get("operation"), str)
                    and task["operation"].startswith("draw_")
                ] if isinstance(tasks, list) else []
                try:
                    return validate_plan(
                        _quiz_plan(quiz, user_message, draw_tasks),
                        user_message=user_message, point_names=state_points, canvas_objects=canvas_objects,
                    )
                except PlanValidationError as exc:
                    logger.info("Bỏ qua kế hoạch vẽ của bài trắc nghiệm: %s", exc)
                    return validate_plan(_quiz_plan(quiz, user_message, []))
            if isinstance(raw_plan, dict) and "geometry_commands" in raw_plan:
                return validate_plan(raw_plan)
            if isinstance(raw_plan, dict):
                raw_plan = ensure_answer_task(raw_plan, user_message)
            normalized = validate_plan(
                raw_plan,
                user_message=user_message,
                point_names=state_points,
                canvas_objects=canvas_objects,
                occupied_point_names=occupied_point_names,
            )
            if CALCULATION_SKILLS.intersection(selected) and normalized["needs_symbolic_compute"]:
                for task in normalized["tasks"]:
                    if task["operation"] == "answer" and "math_context" not in task["input"]:
                        raise PlanValidationError(
                            f"{task['id']}: thiếu input.math_context gồm givens, variables, conditions và goals."
                        )
            if simple_cube:
                if [task["operation"] for task in normalized["tasks"]] != ["draw_cube"]:
                    raise PlanValidationError("Yêu cầu chỉ vẽ lập phương cần đúng một task draw_cube.")
                normalized.update(
                    needs_visual=True, visual_dimension="3d", problem_type="geometry", domains=["geometry"],
                    ambiguous=False, needs_symbolic_compute=False, needs_object_reference=False, target_ref=None,
                    notes=["Dùng cạnh 1 làm kích thước minh họa."] if simple_cube[1] is None else [],
                )
            return resolve_plan_references(normalized, user_message, state)

        normalized_plan = None

        def validate_proposal(raw_plan):
            nonlocal normalized_plan
            normalized_plan = prepare(raw_plan)
            return normalized_plan

        try:
            raw_plan = self.llm_client.generate_json(
                system_prompt=build_planner_prompt(selected, ALLOWED_OPERATIONS),
                user_prompt=prompt,
                temperature=0.2,
                validate=validate_proposal,
            )
            plan = normalized_plan if normalized_plan is not None else prepare(raw_plan)
        except LLMClientError as exc:
            if not multiple_choice:
                raise
            logger.info("Không nhận được kế hoạch trắc nghiệm, tiếp tục trả lời: %s", exc)
            plan = validate_plan(_quiz_plan({}, user_message, []))
        except PlanValidationError:
            if not simple_cube:
                raise
            # This command contains enough information for the standard cube template.
            plan = prepare({"tasks": [{"domain": "geometry", "operation": "draw_cube"}]})
        return plan


def create_plan(
    user_message: str,
    state: Optional[Dict[str, Any]] = None,
    llm_client: Optional[LLMClient] = None,
) -> Dict[str, Any]:
    """Convenience function for use by a FastAPI route or a LangGraph node."""
    return Orchestrator(llm_client=llm_client).create_plan(
        user_message=user_message,
        state=deepcopy(state or {}),
    )
