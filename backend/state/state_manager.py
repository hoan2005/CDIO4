
# backend/state/state_manager.py

from contextlib import contextmanager
from copy import deepcopy
from threading import RLock
from typing import Any, Dict, List, Optional

from geometry_validator.dependency_graph import GeometryDependencyGraph
from geometry_validator.mutation_constraints import constrained_points, enforce_mutation, point_mode
from geometry_validator.geometry_model import build_geometry_model, object_points
from geometry_validator.geometry_registry import (
    NameManager, build_registry, constraint_refs, referenced_ids, remap_geometry,
)


class CanvasRevisionError(ValueError):
    pass


CANVAS_FIELDS = (
    "canvas_objects", "geometry_model", "geometry_registry", "coordinate_control",
    "constraints", "selected_object_ids", "problem_context", "focus_id",
)


class StateManager:
    """
    Quản lý State riêng cho từng conversation.

    - canvas_objects: các đối tượng hiện có trên Canvas.
    - coordinate_control: thông tin tọa độ cố định / được phép thay đổi.
    - constraints: trạng thái kiểm tra các ràng buộc hình học.
    - tasks: danh sách task của lượt xử lý hiện tại.
    """

    def __init__(self):
        self._states: Dict[str, dict] = {}
        self._lock = RLock()
        self._history: dict[str, tuple[list[dict], list[dict]]] = {}

    # ==================================================
    # 1. TẠO STATE
    # ==================================================

    def create_initial_state(self, conversation_id: str ="") -> dict:
        return {
            "conversation_id": conversation_id,
            "summary": "",
            "recent_turns": [],
            "canvas_objects": {},
            "geometry_model": {
                "points": {},
                "objects": {},
                "constructions": {},
                "dependents": {},
            },
            "geometry_registry": build_registry({}),
            "selected_object_ids": [],
            "problem_context": None,
            "coordinate_control": {},
            "constraints": {},
            "tasks": [],
            "focus_id": None,
            "revision": 0,
            "canvas_revision": 0,
        }

    def get_state(self, conversation_id: str) -> dict:
        """
        Lấy bản sao State để đọc dữ liệu.
        Không trả trực tiếp dictionary nội bộ để tránh bị sửa ngoài ý muốn.
        """
        if not conversation_id:
            raise ValueError("conversation_id không được để trống")

        with self._lock:
            if conversation_id not in self._states:
                self._states[conversation_id] = (
                    self.create_initial_state(conversation_id)
                )

            state = self._states[conversation_id]
            if "geometry_registry" not in state:
                self._refresh_registry(state)
            return deepcopy(state)

    def canvas_metadata(self, conversation_id, *, include_objects=False):
        with self._lock:
            state = self._get_internal_state(conversation_id)
            constrained = constrained_points(state)
            result = {
                "canvas_revision": state["canvas_revision"],
                "point_modes": {key: point_mode(state, key, constrained)
                                for key in state["geometry_registry"]["points"]},
            }
            if include_objects:
                result["objects"] = deepcopy(list(state["canvas_objects"].values()))
            return result

    @contextmanager
    def canvas_transaction(self, conversation_id: str, expected_revision: int | None = None, *, history=None, preview=False):
        """Validate and journal one successful change across the Canvas entry points."""
        with self._lock:
            existed = conversation_id in self._states
            current = self._get_internal_state(conversation_id)
            if expected_revision is not None and current["canvas_revision"] != expected_revision:
                if preview and not existed:
                    self._states.pop(conversation_id)
                raise CanvasRevisionError("Canvas đã đổi trong lúc xử lý. Hãy thử lại sau khi đồng bộ.")
            original = deepcopy(current)
            committed = False
            undo, redo = ([], []) if preview else self._history.setdefault(conversation_id, ([], []))
            source, destination = (undo, redo) if history == "undo" else (redo, undo)

            def commit():
                nonlocal committed
                if history is None:
                    enforce_mutation(original, current)
                committed = True

            try:
                yield commit
            except BaseException:
                if preview and not existed:
                    self._states.pop(conversation_id, None)
                else:
                    self._states[conversation_id] = original
                raise
            if preview and not existed:
                self._states.pop(conversation_id, None)
            elif preview or not committed:
                self._states[conversation_id] = original
            elif current["canvas_revision"] != original["canvas_revision"]:
                snapshot = {key: original[key] for key in CANVAS_FIELDS}
                if history:
                    source.pop()
                    destination.append(snapshot)
                else:
                    undo.append(snapshot)
                    del undo[:-40]
                    redo.clear()

    def restore_canvas_history(self, conversation_id, direction):
        with self._lock:
            current = self._get_internal_state(conversation_id)
            undo, redo = self._history[conversation_id]
            source = undo if direction == "undo" else redo
            if source:
                current.update(deepcopy(source[-1]))
                self._canvas_changed(current)
                if current["problem_context"]:
                    current["problem_context"]["canvas_revision"] = current["canvas_revision"]

    def _get_internal_state(self, conversation_id: str) -> dict:
        """Chỉ gọi bên trong StateManager."""
        if conversation_id not in self._states:
            self._states[conversation_id] = (
                self.create_initial_state(conversation_id)
            )

        return self._states[conversation_id]

    def _increase_revision(self, state: dict) -> None:
        state["revision"] += 1

    def _canvas_changed(self, state: dict) -> None:
        state["canvas_revision"] = state.get("canvas_revision", 0) + 1
        self._increase_revision(state)

    # ==================================================
    # 2. QUẢN LÝ CANVAS OBJECTS
    # ==================================================

    @staticmethod
    def _merge_nested_dict(current: Optional[dict], incoming: Optional[dict]) -> dict:
        """Merge dict metadata without discarding keys already stored."""
        result = deepcopy(current) if isinstance(current, dict) else {}
        if isinstance(incoming, dict):
            for key, value in incoming.items():
                if isinstance(value, dict) and isinstance(result.get(key), dict):
                    result[key] = {**result[key], **deepcopy(value)}
                else:
                    result[key] = deepcopy(value)
        return result

    @staticmethod
    def _extract_object_control(obj: dict, coordinate_control: Optional[dict]) -> dict:
        """Return per-point controls for this object, never a global control map."""
        embedded = obj.get("coordinate_control")
        supplied = coordinate_control
        if isinstance(embedded, dict) and isinstance(supplied, dict):
            return StateManager._merge_nested_dict(embedded, supplied)
        if isinstance(supplied, dict):
            return deepcopy(supplied)
        if isinstance(embedded, dict):
            return deepcopy(embedded)
        return {}

    def add_object(
        self,
        conversation_id: str,
        obj: dict,
        coordinate_control: Optional[dict] = None,
    ) -> None:
        """Thêm object và đồng bộ metadata coordinate_control theo tên điểm.

        `coordinate_control` ở đây là map theo tên điểm, ví dụ
        {"A": {"source": "llm", "fixed": False, "editable": True}},
        không phải map toàn cục dạng {object_id: {...}}.
        """
        if not isinstance(obj, dict):
            raise TypeError("obj phải là dictionary")

        object_id = obj.get("id")
        if not isinstance(object_id, str) or not object_id.strip():
            raise ValueError("Object phải có id hợp lệ")
        if not conversation_id:
            raise ValueError("conversation_id không được để trống")

        with self._lock:
            state = self._get_internal_state(conversation_id)
            if object_id in state["canvas_objects"]:
                raise ValueError(f"Object '{object_id}' đã tồn tại")

            stored = deepcopy(obj)
            controls = self._extract_object_control(stored, coordinate_control)
            if controls:
                stored["coordinate_control"] = deepcopy(controls)
                state["coordinate_control"].update(deepcopy(controls))

            state["canvas_objects"][object_id] = stored
            if stored.get("kind") not in {"angle", "equal_segments"}:
                state["focus_id"] = object_id
            self._refresh_registry(state)
            self._canvas_changed(state)

    def update_object(
        self,
        conversation_id: str,
        object_id: str,
        updates: dict,
        coordinate_control: Optional[dict] = None,
    ) -> None:
        """Cập nhật object; merge các map tọa độ/control thay vì ghi đè mất dữ liệu."""
        if not isinstance(updates, dict):
            raise TypeError("updates phải là dictionary")
        if "id" in updates and updates["id"] != object_id:
            raise ValueError("Không được thay đổi id của object")
        if not conversation_id:
            raise ValueError("conversation_id không được để trống")

        with self._lock:
            state = self._get_internal_state(conversation_id)
            current = state["canvas_objects"].get(object_id)
            if current is None:
                raise KeyError(f"Không tìm thấy object '{object_id}'")

            patch = deepcopy(updates)
            incoming_controls = coordinate_control
            if incoming_controls is None:
                incoming_controls = patch.get("coordinate_control")

            # Nested maps cần merge để update một vài điểm không làm mất điểm khác.
            for field in ("coordinates", "coordinate_control"):
                if isinstance(patch.get(field), dict):
                    patch[field] = self._merge_nested_dict(current.get(field), patch[field])

            current.update(patch)
            controls = self._extract_object_control(current, incoming_controls)
            if controls:
                current["coordinate_control"] = deepcopy(controls)
                state["coordinate_control"].update(deepcopy(controls))

            state["focus_id"] = object_id
            self._refresh_registry(state)
            self._canvas_changed(state)
            self._invalidate_constraints(state, {object_id})

    def set_display_style(self, conversation_id, object_id, patch):
        with self._lock:
            state = self._get_internal_state(conversation_id)
            obj = state["canvas_objects"][object_id]
            style = {**obj.get("display_style", {}), **patch}
            if style != obj.get("display_style", {}):
                obj["display_style"] = style
                self._canvas_changed(state)

    def get_dependent_object_ids(self, conversation_id: str, object_id: str) -> list[str]:
        """Return transitive objects constructed from points owned by object_id."""
        state = self.get_state(conversation_id)
        objects = state.get("canvas_objects") or {}
        target = objects.get(object_id)
        registry = state["geometry_registry"]
        if not isinstance(target, dict) and object_id not in registry["points"]:
            raise KeyError(f"Không tìm thấy object '{object_id}'")

        graph = GeometryDependencyGraph(state)
        dirty = {object_id}
        pending = [object_id]
        while pending:
            key = pending.pop()
            refs = registry["objects"].get(key, {}).get("point_ids", {})
            owned = {ref for ref in refs.values()
                     if registry["points"].get(ref, {}).get("object_ids") == [key]}
            users = registry["points"].get(key, {}).get("object_ids", [])
            affected = (graph.reverse[key] | owned | set(users)) - dirty
            dirty.update(affected)
            pending.extend(affected)
        return [key for key in objects if key != object_id and key in dirty]

    @staticmethod
    def _refresh_registry(state):
        objects = state["canvas_objects"]
        state["geometry_model"] = build_geometry_model(objects)
        state["geometry_registry"] = build_registry(objects, state.get("geometry_registry"))
        for constraint in state.get("constraints", {}).values():
            if "point_refs" not in constraint:
                StateManager._bind_constraint(state["geometry_registry"], constraint)
        state["selected_object_ids"] = [
            object_id for object_id in state.get("selected_object_ids", []) if object_id in objects
        ]

    def set_problem_context(self, conversation_id, context):
        with self._lock:
            state = self._get_internal_state(conversation_id)
            state["problem_context"] = deepcopy(context)

    def select_objects(self, conversation_id, object_ids):
        with self._lock:
            state = self._get_internal_state(conversation_id)
            if any(key not in state["canvas_objects"] for key in object_ids):
                raise ValueError("Đối tượng được chọn không còn trên Canvas.")
            state["selected_object_ids"] = list(dict.fromkeys(object_ids))
            return list(state["selected_object_ids"])

    def rename_geometry(self, conversation_id, object_id, label):
        """Rename a point and its display projections in one state operation."""
        with self._lock:
            state = self._get_internal_state(conversation_id)
            registry = state.get("geometry_registry") or build_registry(state["canvas_objects"])
            index = registry["objects"].get(object_id)
            point = registry["points"].get(object_id)
            if index is None and point is None:
                raise ValueError("Đối tượng cần đổi tên không còn trên Canvas.")
            manager = NameManager()
            label = manager.clean(label)
            if point is None:
                obj = state["canvas_objects"][object_id]
                occupied = {
                    other["label"] for key, other in registry["objects"].items()
                    if key != object_id and set(index["group_ids"]).intersection(other["group_ids"])
                }
                obj["label"] = manager.require_available(label, occupied)
                changes = [obj]
            else:
                # A shared point must have a valid label in every group that uses it.
                group_ids = set(point["group_ids"])
                occupied = {
                    candidate["label"] for key, candidate in registry["points"].items()
                    if key != object_id and group_ids.intersection(candidate["group_ids"])
                }
                manager.require_available(label, occupied)
                changes = []
                for key, obj_index in registry["objects"].items():
                    aliases = {name: label for name, ref in obj_index["point_ids"].items() if ref == object_id}
                    if not aliases:
                        continue
                    obj = state["canvas_objects"][key]
                    renamed = remap_geometry(obj, aliases)
                    renamed["point_ids"] = {aliases.get(name, name): ref for name, ref in obj_index["point_ids"].items()}
                    # Pin migrated dependencies before their display keys change.
                    specs = {
                        ref: deepcopy(spec) for ref, spec in registry["constructions"].items()
                        if registry["construction_objects"][ref] == key
                    }
                    if specs:
                        renamed["construction_refs"] = specs
                    if obj.get("kind") == "point" and obj.get("label") in aliases:
                        renamed["label"] = label
                    elif isinstance(obj.get("vertices"), list) and obj.get("label") == "".join(obj["vertices"]):
                        renamed["label"] = "".join(renamed["vertices"])
                    state["canvas_objects"][key] = renamed
                    changes.append(renamed)
                for key, constraint in state["constraints"].items():
                    if object_id not in referenced_ids(constraint.get("point_refs", {}), registry["points"]):
                        continue
                    state["constraints"][key] = remap_geometry(constraint, {point["label"]: label})
            self._refresh_registry(state)
            self._canvas_changed(state)
            return deepcopy(changes)

    def remove_object(
        self,
        conversation_id: str,
        object_id: str,
    ) -> dict:
        """
        Xóa object khỏi State và trả về object đã xóa.
        """
        with self._lock:
            state = self._get_internal_state(conversation_id)

            if object_id not in state["canvas_objects"]:
                raise KeyError(f"Không tìm thấy object '{object_id}'")

            removed = state["canvas_objects"].pop(object_id)

            # Dọn control theo tên điểm thuộc object vừa xóa, nhưng giữ lại
            # control nếu điểm đó vẫn còn được object khác sử dụng.
            removed_names = set()
            point_names = removed.get("point_names")
            if isinstance(point_names, (list, tuple)):
                removed_names.update(str(name) for name in point_names)
            coordinates = removed.get("coordinates")
            if isinstance(coordinates, dict):
                removed_names.update(str(name) for name in coordinates)
            if removed.get("kind") == "point" and removed.get("label"):
                removed_names.add(str(removed["label"]))
            embedded_controls = removed.get("coordinate_control")
            if isinstance(embedded_controls, dict):
                removed_names.update(str(name) for name in embedded_controls)

            still_used = set()
            for other in state["canvas_objects"].values():
                names = other.get("point_names")
                if isinstance(names, (list, tuple)):
                    still_used.update(str(name) for name in names)
                coords = other.get("coordinates")
                if isinstance(coords, dict):
                    still_used.update(str(name) for name in coords)
                if other.get("kind") == "point" and other.get("label"):
                    still_used.add(str(other["label"]))
                controls = other.get("coordinate_control")
                if isinstance(controls, dict):
                    still_used.update(str(name) for name in controls)

            for point_name in removed_names - still_used:
                state["coordinate_control"].pop(point_name, None)
            state["coordinate_control"].pop(object_id, None)

            # Các constraint tham chiếu đến object đã xóa không còn
            # được coi là đã xác minh trên hình hiện tại.
            self._invalidate_constraints(state, {object_id})

            if state["focus_id"] == object_id:
                state["focus_id"] = next(
                    (
                        candidate_id
                        for candidate_id, candidate in reversed(list(state["canvas_objects"].items()))
                        if candidate.get("kind") not in {"angle", "equal_segments"}
                    ),
                    None,
                )

            self._refresh_registry(state)
            self._canvas_changed(state)

            return deepcopy(removed)

    def delete_geometry(self, conversation_id, object_id):
        """Remove a geometry object and its dependents in the active transaction."""
        with self._lock:
            state = self._get_internal_state(conversation_id)
            keys = [object_id, *self.get_dependent_object_ids(conversation_id, object_id)]
            return {key: self.remove_object(conversation_id, key) for key in keys if key in state["canvas_objects"]}

    def clear_canvas(self, conversation_id: str) -> list[str]:
        """Remove every canvas object and reset geometry metadata for the conversation."""
        with self._lock:
            state = self._get_internal_state(conversation_id)
            removed_ids = list(state["canvas_objects"])

            state["canvas_objects"] = {}
            state["geometry_model"] = {
                "points": {},
                "objects": {},
                "constructions": {},
                "dependents": {},
            }
            state["geometry_registry"] = build_registry({})
            state["selected_object_ids"] = []
            state["problem_context"] = None
            state["coordinate_control"] = {}
            state["constraints"] = {}
            state["tasks"] = []
            state["focus_id"] = None

            if removed_ids:
                self._canvas_changed(state)

            return removed_ids

    def get_object(
        self,
        conversation_id: str,
        object_id: str,
    ) -> Optional[dict]:
        state = self.get_state(conversation_id)
        obj = state["canvas_objects"].get(object_id)
        return deepcopy(obj) if obj is not None else None

    # ==================================================
    # 3. QUẢN LÝ TỌA ĐỘ
    # ==================================================

    
    def set_coordinate_control(
        self,
        conversation_id: str,
        object_id: str,
        control: dict,
    ) -> None:
        """Lưu metadata quyền điều khiển cho một điểm.

        Tham số `object_id` được giữ tên cũ để tương thích API, nhưng trong
        pipeline hình học giá trị này thường là tên điểm (A, B, C...), không
        phải id của Canvas object. Vì vậy không ép buộc nó phải tồn tại trong
        canvas_objects.
        """
        if not conversation_id:
            raise ValueError("conversation_id không được để trống")
        if not isinstance(object_id, str) or not object_id.strip():
            raise ValueError("Tên điểm/object không hợp lệ")
        if not isinstance(control, dict):
            raise TypeError("control phải là dict")

        with self._lock:
            state = self._get_internal_state(conversation_id)
            state["coordinate_control"][object_id] = self._merge_nested_dict(
                state["coordinate_control"].get(object_id), control
            )

            # Đồng bộ metadata nhúng trong những object có chứa điểm này.
            for obj in state["canvas_objects"].values():
                names = set()
                point_names = obj.get("point_names")
                if isinstance(point_names, (list, tuple)):
                    names.update(str(name) for name in point_names)
                coordinates = obj.get("coordinates")
                if isinstance(coordinates, dict):
                    names.update(str(name) for name in coordinates)
                label = obj.get("label")
                if label:
                    names.add(str(label))
                if object_id in names:
                    obj_controls = obj.setdefault("coordinate_control", {})
                    obj_controls[object_id] = self._merge_nested_dict(
                        obj_controls.get(object_id), control
                    )

            self._increase_revision(state)

    # ==================================================
    # 4. QUẢN LÝ CONSTRAINTS
    # ==================================================

    def set_constraint(
        self,
        conversation_id: str,
        constraint_id: str,
        constraint: dict,
    ) -> None:
        """
        Ví dụ:
        {
            "type": "perpendicular_lines",
            "object_ids": ["line_AB", "line_SC"],
            "status": "pending",
            "method": None,
            "checked_revision": None
        }
        """
        if not constraint_id:
            raise ValueError("constraint_id không được để trống")

        with self._lock:
            state = self._get_internal_state(conversation_id)

            item = deepcopy(constraint)
            item.setdefault("status", "pending")
            item.setdefault("method", None)
            item.setdefault("checked_revision", None)

            self._bind_constraint(state["geometry_registry"], item)
            state["constraints"][constraint_id] = item

            self._canvas_changed(state)

    @staticmethod
    def _bind_constraint(registry, item):
        if "point_refs" in item:
            return
        bindings = {label: ids[0] for label, ids in registry["point_labels"].items() if len(ids) == 1}
        owned = {}
        for key in item.get("object_ids", []):
            for label, point_id in registry["objects"].get(key, {}).get("point_ids", {}).items():
                owned.setdefault(label, set()).add(point_id)
        bindings.update({label: next(iter(ids)) for label, ids in owned.items() if len(ids) == 1})
        refs = constraint_refs(item, bindings)
        if refs:
            item["point_refs"] = refs

    def update_constraint(
        self,
        conversation_id: str,
        constraint_id: str,
        updates: dict,
    ) -> None:
        with self._lock:
            state = self._get_internal_state(conversation_id)

            if constraint_id not in state["constraints"]:
                raise KeyError(
                    f"Không tìm thấy constraint '{constraint_id}'"
                )

            state["constraints"][constraint_id].update(
                deepcopy(updates)
            )

            self._canvas_changed(state)

    def _invalidate_constraints(
        self,
        state: dict,
        changed_object_ids: set,
    ) -> None:
        """
        Đánh dấu pending những constraint liên quan đến object thay đổi.

        Quy ước: mỗi constraint có trường object_ids là danh sách ID
        của những object mà constraint phụ thuộc vào.
        """
        for constraint in state["constraints"].values():
            related_ids = set(constraint.get("object_ids", []))

            if related_ids.intersection(changed_object_ids):
                constraint["status"] = "pending"
                constraint["method"] = None
                constraint["checked_revision"] = None

    # ==================================================
    # 5. QUẢN LÝ TASKS THEO TỪNG LƯỢT
    # ==================================================

    def start_turn(self, conversation_id: str) -> None:
        """Bắt đầu lượt xử lý mới, xóa danh sách task của lượt trước."""
        with self._lock:
            state = self._get_internal_state(conversation_id)
            state["tasks"] = []
            self._increase_revision(state)

    def set_tasks(
        self,
        conversation_id: str,
        tasks: List[dict],
    ) -> None:
        with self._lock:
            state = self._get_internal_state(conversation_id)
            state["tasks"] = deepcopy(tasks)
            self._increase_revision(state)

    def update_task(
        self,
        conversation_id: str,
        task_id: str,
        updates: dict,
    ) -> None:
        with self._lock:
            state = self._get_internal_state(conversation_id)

            for task in state["tasks"]:
                if task.get("id") == task_id:
                    task.update(deepcopy(updates))
                    self._increase_revision(state)
                    return

            raise KeyError(f"Không tìm thấy task '{task_id}'")

    # ==================================================
    # 6. FOCUS OBJECT
    # ==================================================

    def set_focus(
        self,
        conversation_id: str,
        object_id: Optional[str],
    ) -> None:
        with self._lock:
            state = self._get_internal_state(conversation_id)

            if (
                object_id is not None
                and object_id not in state["canvas_objects"]
            ):
                raise KeyError(f"Không tìm thấy object '{object_id}'")

            state["focus_id"] = object_id
            self._increase_revision(state)

    # ==================================================
    # 7. LỊCH SỬ HỘI THOẠI
    # ==================================================

    def add_turn(
        self,
        conversation_id: str,
        user_message: str,
        assistant_message: str,
    ) -> None:
        with self._lock:
            state = self._get_internal_state(conversation_id)

            state["recent_turns"].append({
                "problem_id": (state.get("problem_context") or {}).get("problem_id"),
                "user": user_message,
                "assistant": assistant_message,
            })

            # Giữ một số lượt gần nhất để State không tăng vô hạn.
            state["recent_turns"] = state["recent_turns"][-10:]

            self._increase_revision(state)

    def update_summary(
        self,
        conversation_id: str,
        summary: str,
    ) -> None:
        with self._lock:
            state = self._get_internal_state(conversation_id)
            state["summary"] = summary
            self._increase_revision(state)

    # ==================================================
    # 8. XÓA STATE CỦA MỘT CONVERSATION
    # ==================================================

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            if conversation_id in self._states:
                del self._states[conversation_id]
                self._history.pop(conversation_id, None)
                return True

            return False


# Dùng chung một StateManager trong backend.
# state_manager = StateManager()
