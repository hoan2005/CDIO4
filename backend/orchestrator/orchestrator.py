"""Orchestrator: convert a user request and current state into an execution plan."""

from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional

from math_engine.draw.Common import clean_vertex_names, positive_number

from .llm_client import LLMClient, LLMClientError
from .planning_skills import (
    CALCULATION_SKILLS,
    CLASSIFIER_PROMPT,
    build_planner_prompt,
    match_planning_skills,
    validate_skill_selection,
)
from .prompt import build_orchestrator_user_prompt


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
    "clarify"
}

ALLOWED_DIMENSIONS = {"2d", "3d", None}
ALLOWED_PROBLEM_TYPES = {
    "geometry", "algebra", "calculus", "probability", "statistics", "other", "ambiguous"
}
CANVAS_OPERATIONS = ALLOWED_OPERATIONS - {"answer", "clarify"}
ANSWER_REQUEST_PATTERN = re.compile(
    r"\b(?:tính|giải|chứng minh|tìm|xác định|rút gọn|tính toán|"
    r"bao nhiêu|giá trị|answer|solve|calculate|compute|prove|find)\b",
    re.IGNORECASE,
)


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
        if task.get("operation") not in {"update_object", "remove_object"}:
            continue
        task_input = task.setdefault("input", {})
        reference = (
            task.get("object_id")
            or task_input.get("object_id")
            or task_input.get("target_id")
            or task_input.get("target_ref")
            or updated.get("target_ref")
        )
        resolved, candidates = _resolve_object_reference(reference, user_message, state)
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
    if not has_canvas_task or has_answer_task or not ANSWER_REQUEST_PATTERN.search(user_message):
        return plan

    updated = dict(plan)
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


def validate_plan(plan: Dict[str, Any], *, user_message: str = "",
                  point_names: set[str] | None = None) -> Dict[str, Any]:
    """
    Validate and normalize the LLM plan before it reaches the execution controller.
    This validates the plan structure, not the mathematical correctness of constraints.
    """
    if not isinstance(plan, dict):
        raise PlanValidationError("Plan phải là một dictionary/JSON object.")

    problem_type = plan.get("problem_type", "other")
    if not isinstance(problem_type, str) or problem_type not in ALLOWED_PROBLEM_TYPES:
        problem_type = "other"

    dimension = plan.get("visual_dimension")
    if not isinstance(dimension, str) or dimension not in ALLOWED_DIMENSIONS:
        dimension = None

    tasks = plan.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise PlanValidationError("Plan phải có danh sách tasks không rỗng.")

    normalized_tasks: List[Dict[str, Any]] = []
    occupied_names = set(point_names or ())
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
            name = task_input.get("name")
            if not isinstance(name, str) or not name.strip():
                raise PlanValidationError(f"{task_id}: thiếu tên của điểm cần vẽ.")
            if "coordinates" in task_input and not isinstance(task_input["coordinates"], dict):
                raise PlanValidationError(f"{task_id}: tọa độ phải là object theo tên điểm.")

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

        normalized_tasks.append({
            "id": task_id,
            "domain": task.get("domain", "other"),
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

    needs_symbolic_compute = plan.get("needs_symbolic_compute", False)
    if not isinstance(needs_symbolic_compute, bool):
        raise PlanValidationError("needs_symbolic_compute phải là true hoặc false.")

    # Keep the normalized schema stable for the downstream controller.
    result = {
        "problem_type": problem_type,
        "domains": plan.get("domains", []),
        "needs_visual": bool(plan.get("needs_visual", False)),
        "visual_dimension": dimension,
        "needs_symbolic_compute": needs_symbolic_compute,
        "needs_object_reference": bool(plan.get("needs_object_reference", False)),
        "target_ref": plan.get("target_ref"),
        "ambiguous": bool(plan.get("ambiguous", problem_type == "ambiguous")),
        "tasks": normalized_tasks,
        "notes": plan.get("notes", []),
    }
    if not isinstance(result["domains"], list):
        result["domains"] = []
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

        state = state or {}
        sample_fields = {"function": {"points", "segments"}, "area_between": {"bands"}}
        canvas_objects = {
            object_id: {
                key: value for key, value in obj.items()
                if key not in sample_fields.get(obj.get("kind"), ())
            } if isinstance(obj, dict) else obj
            for object_id, obj in (state.get("canvas_objects") or {}).items()
        }
        prompt = build_orchestrator_user_prompt(
            user_message=user_message.strip(),
            summary=state.get("summary", ""),
            recent_turns=state.get("recent_turns", []),
            canvas_objects=canvas_objects,
            geometry_model=state.get("geometry_model", {}),
        )

        state_points = set((state.get("geometry_model") or {}).get("points") or {})
        simple_cube = _SIMPLE_CUBE_REQUEST.fullmatch(user_message.strip())
        try:
            selection = self.llm_client.generate_json(
                system_prompt=CLASSIFIER_PROMPT,
                user_prompt=prompt,
                temperature=0,
                stage="classify",
            )
            selected = validate_skill_selection(selection)
        except (LLMClientError, ValueError):
            logger.info("Không nhận được phân loại Gemini hợp lệ, dùng quy tắc nhận diện cục bộ.")
            selected = match_planning_skills(user_message)
        if simple_cube:
            selected = ["cube"]

        def prepare(raw_plan):
            normalized = validate_plan(
                ensure_answer_task(raw_plan, user_message) if isinstance(raw_plan, dict) else raw_plan,
                user_message=user_message,
                point_names=state_points,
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
            return normalized_plan if normalized_plan is not None else prepare(raw_plan)
        except PlanValidationError:
            if not simple_cube:
                raise
            # This command contains enough information for the standard cube template.
            return prepare({"tasks": [{"domain": "geometry", "operation": "draw_cube"}]})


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
