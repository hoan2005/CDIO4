"""Resolve the objects a turn can see before building either LLM prompt."""

import re
import unicodedata
from dataclasses import asdict, dataclass, field

from geometry_validator.geometry_registry import (
    NameManager, build_registry, new_id, referenced_ids, related_objects,
)


class ContextError(ValueError):
    pass


@dataclass
class ProblemContext:
    problem_id: str
    question: str
    selected_object_ids: list[str]
    target_object_ids: list[str]
    target_group_ids: list[str]
    givens: list[str]
    assumptions: list[str]
    canvas_revision: int
    data_provenance: dict = field(default_factory=dict)


def folded(text):
    return "".join(
        char for char in unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
        if not unicodedata.combining(char)
    )


_NEW_SHAPE = re.compile(
    r"\b(?:ve|dung|tao|cho|xet)\s+(?:(?:them|mot|hai|ba)\s+)*(?:tam giac|tu giac|da giac|hinh (?:vuong|chu nhat|thang|binh hanh|thoi|lap phuong|hop|chop|non|tru|cau)|duong tron|elip|hypebol|mat phang|mat cau|khoi )|\b(?:ve|tao|dung) them (?:diem|doan)\b"
)
_RECENT = re.compile(r"\b(?:vua ve|vua tao|vua dung|hinh nay|hinh do|doi tuong nay|cua no|hinh truoc)\b")
_FOLLOW_UP = re.compile(r"^(?:va |con |tiep |vay |neu |the thi |vi sao|giai thich them)|\b(?:day hinh|canh day|do dai canh|buoc truoc)\b")


def requested_existing_points(question):
    """Read explicitly named existing points from a reuse phrase."""
    text = folded(question)
    symbol = r"[a-z](?:[0-9]+|['′])?(?!\w)"
    names = rf"{symbol}(?:(?:\s*,\s*|\s+va\s+){symbol})*"
    match = re.search(
        rf"\b(?:su dung|dung(?: lai)?|lay) (?:lai )?(?:(?:mot|hai|ba|bon|cac) )?diem "
        rf"({names}) (?:da co|tren canvas)\b",
        text,
    )
    return {NameManager.key(name.upper()) for name in re.split(r"\s*,\s*|\s+va\s+", match[1])} if match else set()



def named_triangle_references(question, registry, preferred_points=()):
    """Bind existing vertices when the user adds a triangle naming new and existing points."""
    text = folded(question)
    if re.search(r"\b(?:doc lap|tam giac [a-z0-9']+ khac|khong (?:dung )?chung)\b", text):
        return {}
    match = re.search(
        r"(?i:\b(?:vẽ|dựng|tạo|ve|dung|tao) (?:thêm|them) (?:(?:một|mot) )?tam (?:giác|giac))\s+"
        r"((?:[A-Z](?:[0-9₀-₉]+|['′])?){3})(?!\w)",
        question,
    )
    if not match:
        return {}
    names = [NameManager.key(name.upper()) for name in re.findall(r"[A-Za-z](?:[0-9₀-₉]+|['′])?", match[1])]
    candidates = {
        name: point_candidates(name, registry, preferred_points) or point_candidates(name, registry)
        for name in names
    }
    if all(candidates.values()) or not any(candidates.values()):
        return {}
    result = {}
    for name, ids in candidates.items():
        if len(ids) > 1:
            raise ContextError(f"Có nhiều điểm {name}. Hãy chọn hình chứa điểm {name} cần sử dụng.")
        if ids:
            result[name] = ids[0]
    return result

def independent_shape(question):
    text = folded(question)
    return bool(_NEW_SHAPE.search(text) and not (
        _RECENT.search(text) or requested_existing_points(question) or re.search(r"\b(?:dung chung|chung diem|chung canh|tu cac diem|di qua|da co)\b", text)
    ))


def object_aliases(obj):
    return [value for value in (obj.get("label"), obj.get("name")) if isinstance(value, str) and value]


def resolve_object(reference, state, allowed=None, kind=None):
    objects = state.get("canvas_objects") or {}
    allowed = set(objects) if allowed is None else set(allowed)
    if not isinstance(reference, str) or not reference.strip():
        return []
    if reference in allowed and reference in objects:
        return [reference] if kind is None or objects[reference].get("kind") == kind else []
    key = folded(reference).strip().strip("()")
    for prefix in ("tam giac ", "da giac ", "diem ", "doan ", "duong thang ", "mat phang "):
        if key.startswith(prefix):
            key = key[len(prefix):].strip().strip("()")
            break
    return [
        object_id for object_id, obj in objects.items()
        if object_id in allowed and (kind is None or obj.get("kind") == kind)
        and any(folded(alias) == key for alias in object_aliases(obj))
    ]


def _mentioned(name, text):
    return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text))


def _mentioned_alias(alias, question):
    return _mentioned(alias, question) if len(alias) <= 8 and not any(ch.isspace() for ch in alias) else _mentioned(folded(alias), folded(question))


def point_candidates(reference, registry, candidates=None):
    if reference in registry["points"]:
        ids = [reference]
    else:
        reference = reference.removeprefix("point_")
        ids = registry["point_labels"].get(reference)
        if ids is None:
            key = NameManager.key(reference)
            ids = [
                point_id for label, matches in registry["point_labels"].items()
                if NameManager.key(label) == key for point_id in matches
            ]
    return [point_id for point_id in ids if candidates is None or point_id in candidates]


def _focus_target(state, registry, text=""):
    focus = state.get("focus_id")
    obj = registry["objects"].get(focus)
    if not obj:
        return None
    specific = (
        ("line", r"\b(?:duong|doan)(?: thang)? (?:vua|nay)"),
        ("point", r"\bdiem (?:vua|nay)"),
        ("plane", r"\bmat phang (?:vua|nay)"),
    )
    if any(obj["kind"] == kind and re.search(pattern, text) for kind, pattern in specific):
        return focus
    shape_kinds = {"polygon", "cube", "pyramid", "prism", "circle", "ellipse", "hyperbola", "sphere", "cone", "cylinder"}
    if obj["kind"] in shape_kinds:
        return focus
    shapes = {
        key for group_id in obj["group_ids"] for key in registry["groups"][group_id]["object_ids"]
        if registry["objects"][key]["kind"] in shape_kinds
    }
    return next(iter(shapes)) if len(shapes) == 1 else focus if not shapes else None


def retrieve_context(question, state, selected_object_ids=None):
    objects = state.get("canvas_objects") or {}
    registry = state.get("geometry_registry") or build_registry(objects)
    active = state.get("problem_context") or {}
    selected = [
        key for key in (selected_object_ids if selected_object_ids is not None else state.get("selected_object_ids", []))
        if key in objects
    ]
    text = folded(question)
    fresh = independent_shape(question)
    targets = [key for key in objects if _mentioned(key, question)]
    if not targets:
        preferred = {
            point_id for key in selected
            for point_id in registry["objects"][key]["point_ids"].values()
        }
        references = named_triangle_references(question, registry, preferred)
        targets = [key for key in objects if key in related_objects(registry, references.values())]
    if not targets and not fresh:
        ordinal = re.search(r"\b(tam giac|da giac|hinh) thu (nhat|hai|ba|[1-9][0-9]*)\b", text)
        if ordinal:
            kind = "polygon" if ordinal[1] != "hinh" else None
            candidates = [
                key for key, obj in objects.items() if obj.get("kind") == kind
                or kind is None and obj.get("kind") in {"polygon", "cube", "pyramid", "prism", "circle"}
            ]
            number = {"nhat": 1, "hai": 2, "ba": 3}.get(ordinal[2]) or int(ordinal[2])
            if number > len(candidates):
                raise ContextError("Không tìm thấy hình theo thứ tự đã nêu. Hãy chọn hình trên Canvas.")
            targets = [candidates[number - 1]]
        matches = {
            alias: resolve_object(alias, state)
            for obj in objects.values() for alias in object_aliases(obj)
            if not targets and any(char.isupper() for char in alias) and _mentioned_alias(alias, question)
            and (len(alias) > 1 or re.search(r"\b(?:diem|mat phang|tam|nhan)\b", text))
        }
        for alias, keys in matches.items():
            chosen = [key for key in keys if key in selected]
            if not chosen and len(keys) > 1 and _RECENT.search(text):
                focus = _focus_target(state, registry, text)
                chosen = [focus] if focus in keys else []
            if len(keys) > 1 and not chosen:
                raise ContextError(f"Có nhiều đối tượng mang ký hiệu {alias}. Hãy chọn hình trên Canvas hoặc dùng ID đối tượng.")
            targets.extend(chosen or keys)

        if not targets and re.search(r"\bto(?: mau)?\b", text):
            primes = str.maketrans({"′": "'", "’": "'", "`": "'", "´": "'"})
            for face in re.findall(r"(?<![\w])(?:[A-Z](?:[0-9]+|['′’`´])?){3}(?![\w])", question):
                names = set(re.findall(r"[A-Z](?:[0-9]+|')?", face.translate(primes)))
                matches = [
                    key for key, item in registry["objects"].items()
                    if item["dimension"] == "3d" and names <= item["point_ids"].keys()
                ]
                belonging = {tuple(registry["objects"][key]["point_ids"][name] for name in sorted(names)) for key in matches}
                if len(belonging) > 1:
                    chosen = [key for key in matches if key in selected]
                    if not chosen:
                        raise ContextError("Có nhiều mặt dùng các ký hiệu này. Hãy chọn hình cần tô.")
                    matches = chosen
                targets.extend(matches)

        raw_points = re.findall(r"(?<![\w])[A-Z](?:[₀-₉0-9']*)(?![\w])", question)
        for edge in re.findall(r"\b(?:đoạn|cạnh|đường thẳng)\s+([A-Z][A-Z])\b", question):
            raw_points.extend(edge)
        raw_points = sorted(requested_existing_points(question)) or raw_points
        if not targets and raw_points:
            within = set().union(*(set(registry["objects"][key]["point_ids"].values()) for key in selected))
            for name in raw_points:
                candidates = point_candidates(name, registry, within or None)
                if len(candidates) > 1:
                    raise ContextError(f"Có nhiều điểm {name}. Hãy chọn hình chứa điểm cần dùng.")
                for point_id in candidates:
                    targets.extend(registry["points"][point_id]["object_ids"])
        if not targets and (_RECENT.search(text) or _FOLLOW_UP.search(text)):
            if _RECENT.search(text):
                focus = _focus_target(state, registry, text)
                targets = [focus] if focus in objects else []
            else:
                targets = [key for key in active.get("target_object_ids", []) if key in objects]
        if not targets and (re.search(r"\b(?:dien tich|chu vi|the tich|do|chon|doi ten)\b", text)
                            or _RECENT.search(text) or _FOLLOW_UP.search(text)):
            targets = selected.copy()
        if not targets and re.search(r"\b(?:dien tich|chu vi|the tich)\b", text):
            kinds = {"polygon", "circle", "ellipse", "pyramid", "prism", "cube", "cylinder", "cone", "sphere"}
            shapes = [key for key, obj in objects.items() if obj.get("kind") in kinds]
            refers_to_canvas = re.search(
                r"\b(?:tren canvas|hinh da ve|hinh vua|cua hinh|nay|do)\b|^(?:hay )?(?:tinh|do) (?:dien tich|chu vi|the tich)[.!? ]*$",
                text,
            )
            if refers_to_canvas and len(shapes) > 1:
                raise ContextError("Có nhiều hình phù hợp. Hãy chọn hình cần tính trên Canvas.")
            if refers_to_canvas and len(shapes) == 1:
                targets = shapes
    targets = list(dict.fromkeys(targets))
    if len(targets) > 1 and re.search(r"\b(?:dien tich|chu vi|the tich)\b", text):
        selected_shapes = [key for key in targets if objects[key].get("kind") in {
            "polygon", "pyramid", "prism", "cube", "circle", "ellipse", "sphere", "cone", "cylinder",
        }]
        if len(selected_shapes) > 1 and not re.search(r"\b(?:ca hai|tung|moi|so sanh|tong)\b", text):
            raise ContextError("Có nhiều hình phù hợp. Hãy chọn đúng hình cần tính trên Canvas.")
    same_problem = bool(
        set(targets).intersection(active.get("target_object_ids", []))
        or active and not fresh and not targets and _FOLLOW_UP.search(text)
    )
    group_ids = list(dict.fromkeys(
        group_id for key in targets for group_id in registry["objects"][key]["group_ids"]
    ))
    context = ProblemContext(
        problem_id=active["problem_id"] if same_problem and active.get("problem_id") else new_id("problem"),
        question=question, selected_object_ids=selected, target_object_ids=targets,
        target_group_ids=group_ids, givens=[question],
        assumptions=[
            match.group(1).strip() for match in re.finditer(r"(?:giả sử|giả thiết thêm)\s+([^.!?\n]+)", question, re.I)
        ],
        canvas_revision=state.get("canvas_revision", state.get("revision", 0)),
        data_provenance={"question": "problem_given", "points": {}},
    )
    if same_problem:
        context.givens = list(dict.fromkeys([*active.get("givens", [])[-3:], question]))
    return context


def scoped_context(state, context):
    objects = state.get("canvas_objects") or {}
    registry = state.get("geometry_registry") or build_registry(objects)
    chosen = set(context.target_object_ids)
    for group_id in context.target_group_ids:
        chosen.update(registry["groups"].get(group_id, {}).get("object_ids", []))
    points = set()
    pending = list(chosen)
    while pending:
        key = pending.pop()
        for point_id in registry["objects"].get(key, {}).get("point_ids", {}).values():
            if point_id in points:
                continue
            points.add(point_id)
            spec = registry["constructions"].get(point_id)
            refs = referenced_ids(spec or {}, registry["points"].keys() | objects.keys())
            extra = related_objects(registry, refs) | (refs & objects.keys())
            for ref in extra - chosen:
                chosen.add(ref)
                pending.append(ref)
    constraints = {}
    for key, constraint in (state.get("constraints") or {}).items():
        if not isinstance(constraint, dict):
            continue
        refs = referenced_ids(constraint.get("point_refs", {}), registry["points"])
        if refs and refs <= points or set(constraint.get("object_ids", [])).intersection(chosen):
            constraints[key] = constraint
    context.data_provenance["points"] = {
        point_id: registry["points"][point_id]["provenance"] for point_id in points if point_id in registry["points"]
    }
    context.data_provenance["constraints"] = {
        key: constraint.get("provenance", "unknown") for key, constraint in constraints.items()
    }
    active = state.get("problem_context") or {}
    history = [
        {"user": item["user"][:1500], "assistant": item["assistant"][:1500]}
        for item in state.get("recent_turns", []) if item.get("problem_id") == context.problem_id
    ][-3:]
    return {
        **state,
        "canvas_objects": {key: obj for key, obj in objects.items() if key in chosen},
        "constraints": constraints, "summary": "",
        "recent_turns": history if active.get("problem_id") == context.problem_id else [],
        "problem_context": asdict(context),
        "geometry_registry": {
            "points": {key: point for key, point in registry["points"].items() if key in points},
            "groups": {key: group for key, group in registry["groups"].items() if key in context.target_group_ids},
            "constructions": {key: spec for key, spec in registry["constructions"].items() if key in points},
            "edges": {
                key: edge for key, edge in registry["edges"].items()
                if set(edge["object_ids"]).intersection(chosen) and set(edge["point_ids"]) <= points
            },
        },
    }


def plan_recent_base_midpoint(question, state):
    text = folded(question)
    if not (re.search(r"\b(?:ve|dung|tao|lay)\b", text) and "trung diem" in text and "canh day" in text):
        return None
    if not _RECENT.search(text):
        return None
    context = state["_turn_context"]
    if len(context.target_object_ids) != 1:
        raise ContextError("Hãy chọn hình có cạnh đáy cần dựng trung điểm.")
    object_id = context.target_object_ids[0]
    obj = state["canvas_objects"][object_id]
    registry = state.get("geometry_registry") or build_registry(state["canvas_objects"])
    binding = registry["objects"][object_id]["point_ids"]
    names = obj.get("base_edge")
    if not names:
        explicit_edge = re.search(r"cạnh\s+đáy\s+([A-Z])\s*([A-Z])\b", question)
        if explicit_edge:
            names = list(explicit_edge.groups())
            edges = obj.get("edges") or []
            if edges and not any({edge.get("start"), edge.get("end")} == set(names) for edge in edges):
                raise ContextError("Hai điểm đã nêu không tạo thành một cạnh của hình được chọn.")
    if not names or len(names) != 2 or len(set(names)) != 2 or any(name not in binding for name in names):
        raise ContextError("Hãy chỉ rõ hai đầu mút của cạnh đáy cần dựng trung điểm.")
    label_match = re.search(r"trung điểm\s+([A-Z](?:[0-9₀-₉']*)?)\s+(?:của|trên)", question)
    label = label_match[1] if label_match else NameManager().allocate(set(registry["point_labels"]))
    if label in binding:
        raise ContextError(f"Ký hiệu {label} đã có trong hình. Hãy chọn ký hiệu khác cho trung điểm.")
    return {
        "problem_type": "geometry",
        "needs_visual": True,
        "visual_dimension": obj.get("dimension"),
        "tasks": [{
            "id": "midpoint", "domain": "geometry", "operation": "draw_point", "depends_on": [],
            "input": {
                "name": label,
                "point_refs": {name: binding[name] for name in names},
                "constructions": {label: {"construct": "midpoint", "depends_on": names}},
            },
        }],
        "_canvas_confirmation": f"Đã dựng {label} là trung điểm của cạnh {''.join(names)}.",
    }


def plan_canvas_command(question, state):
    """Handle direct Canvas gestures and explicit commands with a unique target."""
    context = state["_turn_context"]
    if len(context.target_object_ids) != 1:
        return None
    target_id = context.target_object_ids[0]
    text = folded(question).strip()
    if re.search(r"\b(?:roi|sau do|dong thoi|va (?:ve|tao|tinh|doi|xoa|do))\b", text):
        return None
    operation = None
    data = {"object_id": target_id}
    if target_id in question and re.fullmatch(
        rf'(?:hay )?xoa doi tuong ["\']?{re.escape(folded(target_id))}["\']?(?: khoi canvas)?[.!]?', text,
    ):
        operation = "remove_object"
    elif re.match(r"^(?:hay )?chon (?:hinh|doi tuong|tam giac|da giac)\b", text):
        operation = "select_object"
    elif match := re.match(r"^(?:hay )?do (dien tich|chu vi|do dai)\b", text):
        operation = "measure_object"
        data["metric"] = {"dien tich": "area", "chu vi": "perimeter", "do dai": "length"}[match[1]]
    elif re.match(r"^(?:hay )?doi ten (?:hinh|doi tuong)\b", text):
        match = re.search(r"\bthành\s+(.+?)[.!]?$", question.strip(), re.I)
        if match:
            operation = "rename_object"
            data["label"] = match[1].strip().strip('"')
    if not operation:
        return None
    return {
        "tasks": [{
            "id": "canvas_command", "domain": "geometry", "operation": operation,
            "depends_on": [], "input": data,
        }],
        "_canvas_confirmation": "Đã xóa đối tượng.",
    }
