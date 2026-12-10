"""Resolve the objects a turn can see before building either LLM prompt."""

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from math import cos, dist, isclose, radians, sin

from geometry_validator.geometry_registry import (
    NameManager, build_registry, new_id, points_coincide, referenced_ids, related_objects,
)
from geometry_validator.mutation_constraints import point_mode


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


def resolve_canvas_point(reference, state, selected_object_ids=None):
    """Resolve a point ID, using the selection only to disambiguate labels."""
    registry = state["geometry_registry"]
    candidates = point_candidates(reference, registry) or point_candidates(reference.upper(), registry)
    if not candidates:
        raise ContextError(f"Không tìm thấy điểm {reference} trên Canvas.")
    if len(candidates) > 1:
        selected = selected_object_ids if selected_object_ids is not None else state["selected_object_ids"]
        selected_points = {
            point_id for key in selected
            for point_id in registry["objects"].get(key, {}).get("point_ids", {}).values()
        }
        candidates = [key for key in candidates if key in selected_points]
        if len(candidates) != 1:
            raise ContextError(f"Có nhiều điểm mang ký hiệu {reference}. Hãy chọn hình chứa điểm cần dùng hoặc dùng ID điểm.")
    return candidates[0]


_COORDINATE_TERM = r"(?:tọa|toạ|toa)(?:\s+(?:độ|do))?"
_COORDINATE_QUALIFIER = r"(?:hiện tại|hien tai|bây giờ|bay gio|trên Canvas|tren Canvas)"
_COORDINATE_QUESTION_END = r"(?:(?:là|la)\s+)?(?:bao (?:nhiêu|nhieu)|gì|gi|nào|nao)"
_POINT_REFERENCE = r"(?:(?:điểm|diem)\s+)?([\w'′’]+)"
_COORDINATE_QUESTIONS = (
    re.compile(
        rf"{_POINT_REFERENCE}\s+(?:(?:có|co|đang ở|dang o|nằm ở|nam o)\s+)?"
        rf"{_COORDINATE_TERM}(?:\s+{_COORDINATE_QUALIFIER})?\s+{_COORDINATE_QUESTION_END}", re.I,
    ),
    re.compile(
        rf"(?:(?:hãy|hay)\s+)?(?:(?:cho|nêu|neu)\s*(?:(?:tôi|toi)\s+)?(?:(?:biết|biet)\s+)?)?"
        rf"{_COORDINATE_TERM}(?:\s+{_COORDINATE_QUALIFIER})?\s+(?:(?:của|cua)\s+)?"
        rf"{_POINT_REFERENCE}(?:\s+{_COORDINATE_QUALIFIER})?(?:\s+{_COORDINATE_QUESTION_END})?", re.I,
    ),
)


def canvas_coordinate_reference(question):
    """Recognize a direct read of a named point on the Canvas."""
    current = question.strip().rstrip(".!?").strip()
    recent = r"sau khi (?:sửa|sua|kéo|keo|di chuyển|di chuyen|chỉnh sửa|chinh sua)"
    current = re.sub(rf"(?:\s+(?:{_COORDINATE_QUALIFIER}|{recent})|\s*\(\s*{recent}\s*\))$", "", current, flags=re.I)
    for pattern in _COORDINATE_QUESTIONS:
        if match := pattern.fullmatch(current):
            return match[1]
    return None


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


_POINT_SYMBOL = r"[A-Z](?:[0-9₀-₉]+|['′])?"
_COORDINATE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_POSITION = rf"\(\s*({_COORDINATE}(?:\s*[,;]\s*{_COORDINATE}){{1,2}})\s*\)"
_EXPLICIT_SEGMENT = re.compile(
    rf"(?i:(?:(?:hãy|hay)\s+)?(?:vẽ|ve|dựng|dung)\s+(?:đoạn|doan)(?:\s+(?:thẳng|thang))?)\s+"
    rf"({_POINT_SYMBOL})\s*({_POINT_SYMBOL})\s+(?i:với|voi)\s+"
    rf"({_POINT_SYMBOL})\s*{_POSITION}\s*(?:[,;]|(?i:và|va))\s*({_POINT_SYMBOL})\s*{_POSITION}"
    rf"(?:\s*(?:[.;]\s*|,?\s+(?i:và|va|rồi|roi|sau đó|sau do)\s+|[\r\n]+\s*)"
    rf"(?i:(?:vẽ|ve|dựng|dung|tạo|tao)\s+(?:trung điểm|trung diem))\s+({_POINT_SYMBOL})"
    rf"\s+(?i:của|cua)(?:\s+(?i:đoạn(?: thẳng)?|doan(?: thang)?))?\s+"
    rf"({_POINT_SYMBOL})\s*({_POINT_SYMBOL}))?\s*[.!]?\s*",
)


def plan_explicit_segment(question):
    """Build a segment and optional midpoint from explicitly stated coordinates."""
    match = _EXPLICIT_SEGMENT.fullmatch(question.strip())
    if not match:
        return None
    start, end, first, first_position, second, second_position, middle, left, right = match.groups()
    positions = {
        NameManager.key(first): [float(value) for value in re.split(r"[,;]", first_position)],
        NameManager.key(second): [float(value) for value in re.split(r"[,;]", second_position)],
    }
    endpoint_names = {NameManager.key(start), NameManager.key(end)}
    if len(endpoint_names) != 2 or endpoint_names != positions.keys():
        return None
    if middle and (NameManager.key(middle) in endpoint_names
                   or {NameManager.key(left), NameManager.key(right)} != endpoint_names):
        return None
    commands = [
        {"tool": "create_point", "key": key, "label": label, "coordinates": positions[NameManager.key(label)]}
        for key, label in (("start", start), ("end", end))
    ]
    points = ["@start", "@end"]
    commands.append({"tool": "create_segment", "points": points, "label": start + end})
    if middle:
        commands.append({"tool": "create_midpoint", "points": points, "label": middle})
    return {"geometry_commands": commands}


_NAMED_POINT = r"([a-z](?:[0-9]+|')?)"
_SEGMENT_REQUEST = re.compile(
    rf"(?:hay )?(?:ve|dung|tao) (?:mot )?doan(?: thang)? {_NAMED_POINT}\s*{_NAMED_POINT} "
    rf"(?:co )?do dai(?: bang|\s*=)?\s*({_COORDINATE})(?: don vi)?"
    rf"(?:[,;]\s*co dinh (?:diem )?{_NAMED_POINT} tai\s*{_POSITION}"
    rf"(?:[,;]\s*(?:cho|dat) (?:diem )?{_NAMED_POINT} tai\s*{_POSITION})?)?",
)
_SEGMENT_EDIT = re.compile(
    rf"(?:hay )?(?:sua(?: lai)?|dieu chinh|doi)\s+"
    rf"(?:vi tri (?:diem )?{_NAMED_POINT} va (?:diem )?{_NAMED_POINT} (?:sao cho|de) )?"
    rf"doan(?: thang)? {_NAMED_POINT}\s*{_NAMED_POINT} (?:co )?do dai"
    rf"(?: dung)?(?: bang|\s*=)?\s*({_COORDINATE})(?: don vi)?",
)


def plan_fixed_segment(question, state):
    match = _SEGMENT_REQUEST.fullmatch(folded(question).strip().rstrip(".!?"))
    if not match:
        return None
    a, b, raw_length, anchor, anchor_coordinates, endpoint, endpoint_coordinates = match.groups()
    if a == b or (anchor is not None and anchor != a) or (endpoint is not None and endpoint != b):
        raise ContextError("Hãy dùng điểm đầu của đoạn làm điểm cố định và điểm cuối làm đầu mút di chuyển.")
    length = float(raw_length)
    registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects", {}))
    occupied = set(registry["point_labels"])
    labels = NameManager()
    if anchor_coordinates is None:
        positions = [point["coordinates"][0] for point in registry["points"].values() if len(point["coordinates"]) == 2]
        origin = [max(positions) + 2, 0] if positions else [0, 0]
    else:
        origin = [float(value) for value in re.split(r"[,;]", anchor_coordinates)]
    direction = [1, *([0] * (len(origin) - 1))]
    if endpoint_coordinates is not None:
        target = [float(value) for value in re.split(r"[,;]", endpoint_coordinates)]
        if len(target) != len(origin) or not isclose(dist(target, origin), length, rel_tol=1e-9, abs_tol=1e-9):
            raise ContextError("Tọa độ hai đầu mút không khớp với độ dài đã cho.")
        direction = [v - u for u, v in zip(origin, target)]
    reusable = [ref for ref in point_candidates(a.upper(), registry)
                if registry["points"][ref]["coordinates"] == origin]
    if len(reusable) > 1:
        raise ContextError(f"Có nhiều điểm {a.upper()} tại tọa độ đã cho. Hãy chọn một ID riêng.")
    commands = []
    if reusable:
        ref = reusable[0]
        a_label = registry["points"][ref]["label"]
    else:
        ref = "@anchor"
        a_label = labels.drawing_point_label(a.upper(), occupied)
        commands.append({"tool": "create_point", "key": "anchor", "label": a_label,
                         "coordinates": origin, "fixed": True})
    b_label = labels.drawing_point_label(b.upper(), occupied | {a_label})
    segment_label = (a + b).upper()
    commands.append({
        "tool": "create_segment_with_length", "label": segment_label, "endpoint_label": b_label,
        "points": [ref], "length": length, "direction": direction, "lock_anchor": True,
    })
    return {"geometry_commands": commands,
            "canvas_confirmation": f"Đã dựng đoạn {segment_label} dài {length:g}, cố định {a_label}. "
                                   f"Kéo {b_label} sẽ giữ nguyên độ dài."}


def segment_length_edit(question, state, selected_object_ids=None):
    match = _SEGMENT_EDIT.fullmatch(folded(question).strip().rstrip(".!?"))
    if not match:
        return None
    first, second, a, b, length = match.groups()
    if first and {first, second} != {a, b}:
        raise ContextError("Tên hai điểm cần sửa phải khớp với hai đầu mút của đoạn.")
    names = {a.upper(), b.upper()}
    registry = state["geometry_registry"]
    candidates = [
        key for key, obj in state["canvas_objects"].items()
        if obj.get("kind") in {"line", "segment"} and obj.get("extent", "segment") == "segment"
        and ({NameManager.key(name) for name in registry["objects"][key]["point_ids"]} == names
             or NameManager.key(obj.get("label") or "") in {(a + b).upper(), (b + a).upper()})
    ]
    if len(candidates) > 1:
        selected = selected_object_ids if selected_object_ids is not None else state["selected_object_ids"]
        candidates = [key for key in candidates if key in selected]
        if len(candidates) != 1:
            raise ContextError(f"Có nhiều đoạn {a.upper()}{b.upper()}. Hãy chọn đoạn cần sửa.")
    if not candidates:
        raise ContextError(f"Không tìm thấy đoạn {a.upper()}{b.upper()} trên Canvas.")
    return {"tool": "set_segment_length", "target_id": candidates[0], "length": float(length)}


_QUADRILATERAL_REQUEST = re.compile(
    rf"(?:hay )?(?:ve|dung|tao) (?:mot )?(hinh vuong|tu giac tu do) "
    rf"{_NAMED_POINT}\s*{_NAMED_POINT}\s*{_NAMED_POINT}\s*{_NAMED_POINT}"
    rf"(?: (?:tu hai diem(?: tu do)?|voi) {_NAMED_POINT}\s*{_POSITION}"
    rf"\s*(?:,|va)\s*{_NAMED_POINT}\s*{_POSITION})?"
    r"(?: (nhu (?:mot )?tu giac tu do|ban dau la hinh vuong))?"
    rf"(?:[.;,]\s*(?:ve|dung|ke) (?:hai|2) duong cheo {_NAMED_POINT}\s*{_NAMED_POINT}"
    rf" va {_NAMED_POINT}\s*{_NAMED_POINT})?",
)


def plan_quadrilateral(question, state):
    match = _QUADRILATERAL_REQUEST.fullmatch(folded(question).strip().rstrip(".!?"))
    if not match:
        return None
    kind, a, b, c, d, first, first_xy, second, second_xy, modifier, p, q, r, s = match.groups()
    names = [a, b, c, d]
    if len(set(names)) != 4:
        raise ContextError("Tứ giác cần bốn ký hiệu đỉnh khác nhau.")
    if first and {first, second} != {a, b}:
        raise ContextError("Hai điểm nguồn phải là hai đỉnh đầu tiên của tứ giác.")
    if p and {frozenset((p, q)), frozenset((r, s))} != {frozenset((a, c)), frozenset((b, d))}:
        raise ContextError("Hai đường chéo phải nối các cặp đỉnh đối diện.")

    registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects", {}))
    occupied = set(registry["point_labels"])
    labels = NameManager()
    named = []
    for name in names:
        label = labels.drawing_point_label(name.upper(), occupied)
        named.append(label)
        occupied.add(label)
    if first:
        xy = {label: [float(value) for value in re.split(r"[,;]", position)]
              for label, position in ((first, first_xy), (second, second_xy))}
        start, end = xy[a], xy[b]
        if len(start) != 2 or len(end) != 2:
            raise ContextError("Phép dựng tứ giác này cần hai điểm 2D.")
    else:
        positions = [point["coordinates"][0] for point in registry["points"].values() if len(point["coordinates"]) == 2]
        left = max(positions) + 2 if positions else 0
        start, end = [left, 0], [left + 4, 0]

    free = kind == "tu giac tu do" or modifier is not None
    coords = [start, end]
    if free:
        dx, dy = end[0] - start[0], end[1] - start[1]
        coords.extend(([end[0] - dy, end[1] + dx], [start[0] - dy, start[1] + dx]))
    commands = [
        {"tool": "create_point", "key": vertex, "label": label, "coordinates": xy}
        for vertex, label, xy in zip("abcd", named, coords)
    ]
    refs = ["@a", "@b", "@c", "@d"] if free else ["@a", "@b", "@square.vertex3", "@square.vertex4"]
    shape = "tứ giác tự do" if free else "hình vuông"
    commands.append({
        "tool": "create_polygon" if free else "create_square", "key": "square" if not free else "polygon",
        "label": "".join(named), "points": refs if free else refs[:2],
        **({} if free else {"generated_labels": named[2:]}),
    })
    if p:
        for i, j in ((0, 2), (1, 3)):
            commands.append({"tool": "create_segment", "points": [refs[i], refs[j]], "label": named[i] + named[j]})
    return {
        "geometry_commands": commands,
        "canvas_confirmation": f"Đã dựng {shape} {''.join(named)}" + (" và hai đường chéo." if p else "."),
    }


_INTERSECTION_REQUEST = re.compile(
    rf"(?:hay )?(?:ve|dung|tao) (?:hai|2) duong thang {_NAMED_POINT}\s*{_NAMED_POINT} va "
    rf"{_NAMED_POINT}\s*{_NAMED_POINT} cat nhau tai (?:diem )?{_NAMED_POINT}"
    rf"[,;]?\s+(?:voi|cho)\s+({_NAMED_POINT}\s*{_POSITION}(?:\s*(?:[,;]|va)\s*"
    rf"{_NAMED_POINT}\s*{_POSITION}){{3}})",
)


def plan_intersecting_lines(question, state):
    match = _INTERSECTION_REQUEST.fullmatch(folded(question).strip().rstrip(".!?"))
    if not match:
        return None
    a, b, c, d, intersection, declarations = match.groups()[:6]
    names = [a, b, c, d]
    coordinates = {
        name: [float(value) for value in re.split(r"[,;]", position)]
        for name, position in re.findall(rf"{_NAMED_POINT}\s*{_POSITION}", declarations)
    }
    if len(set(names)) != 4 or set(names) != coordinates.keys() or intersection in names:
        raise ContextError("Cần bốn đầu mút khác tên, tọa độ tương ứng và một tên riêng cho giao điểm.")
    registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects", {}))
    occupied = set(registry["point_labels"])
    labels = NameManager()
    commands, attached, display = [], [], []
    for i, name in enumerate(names):
        position = coordinates[name]
        refs = [ref for ref in point_candidates(name.upper(), registry)
                if registry["points"][ref]["coordinates"] == position]
        if len(refs) > 1:
            raise ContextError(f"Có nhiều điểm {name.upper()} ở tọa độ đã nêu. Hãy chỉ rõ ID.")
        if refs:
            ref = refs[0]
            label = registry["points"][ref]["label"]
        else:
            label = labels.drawing_point_label(name.upper(), occupied)
            key = f"point{i}"
            commands.append({"tool": "create_point", "key": key, "label": label, "coordinates": position})
            ref = f"@{key}"
        attached.append(ref)
        display.append(label)
        occupied.add(label)

    line_refs = []
    for i in (0, 2):
        a_ref, b_ref = attached[i:i + 2]
        existing_line = next((key for key, obj in state.get("canvas_objects", {}).items()
                              if obj.get("geometry_command", {}).get("tool") == "create_line"
                              and set(obj["geometry_command"].get("points", [])) == {a_ref, b_ref}), None)
        if existing_line:
            if state["canvas_objects"][existing_line].get("hidden"):
                commands.append({"tool": "set_visibility", "objects": [existing_line], "visible": True})
            line_refs.append(existing_line)
        else:
            key = f"line{i}"
            commands.append({"tool": "create_line", "key": key, "points": [a_ref, b_ref], "label": "".join(display[i:i + 2])})
            line_refs.append(f"@{key}")
    existing_point = next((obj for obj in state.get("canvas_objects", {}).values()
                           if obj.get("label") == intersection.upper()
                           and obj.get("geometry_command", {}).get("tool") == "create_line_intersection"
                           and set(obj["geometry_command"].get("objects", [])) == set(line_refs)), None)
    point_label = existing_point["label"] if existing_point else labels.drawing_point_label(intersection.upper(), occupied)
    if not existing_point:
        commands.append({"tool": "create_line_intersection", "label": point_label, "objects": line_refs})
    elif existing_point.get("hidden"):
        commands.append({"tool": "set_visibility", "objects": [existing_point["id"]], "visible": True})
    confirmation = f"Đã dựng hai đường thẳng {''.join(display[:2])} và {''.join(display[2:])} cắt nhau tại {point_label}."
    return {"geometry_commands": commands, "canvas_confirmation": confirmation} if commands else {
        "canvas_confirmation": confirmation,
    }


_CUBE_REQUEST = re.compile(
    rf"(?:hay )?(?:dung|ve|tao) (?:mot )?hinh lap phuong"
    rf"(?:\s+([a-z]{{4}})\s*\.\s*((?:[a-z]'){{4}}))?\s+(?:co )?canh"
    rf"(?: dai| bang|\s*=)?\s*({_COORDINATE})"
    rf"(?:[.;,]\s*((?:ve|dung|ke) (?:hai|2) duong cheo khong gian))?",
)


def plan_cube_diagonals(question, state):
    match = _CUBE_REQUEST.fullmatch(NameManager.key(folded(question)).strip().rstrip(".!?"))
    if not match:
        return None
    bottom, top, length, diagonals = match.groups()
    if not (bottom or diagonals):
        return None
    bottom = (bottom or "abcd").upper()
    top_names = re.findall(r"[A-Z]'", top.upper()) if top else [name + "'" for name in bottom]
    if len(set(bottom)) != 4 or len(set(top_names)) != 4:
        raise ContextError("Lập phương cần bốn đỉnh phân biệt trên mỗi mặt đáy.")
    registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects", {}))
    occupied = set(registry["point_labels"])
    labels = NameManager()
    names = []
    for proposed in [*bottom, *top_names]:
        name = labels.drawing_point_label(proposed, occupied)
        names.append(name)
        occupied.add(name)
    positions = [point["coordinates"][0] for point in registry["points"].values() if len(point["coordinates"]) == 3]
    left = max(positions) + 2 if positions else 0
    cube_label = "".join(names[:4]) + "." + "".join(names[4:])
    commands = [
        {"tool": "create_point", "key": "anchor", "label": names[0], "coordinates": [left, 0, 0]},
        {"tool": "create_cube", "key": "cube", "label": cube_label, "length": float(length),
         "points": ["@anchor"], "normal": [0, 0, 1], "generated_labels": names[1:]},
    ]
    if diagonals:
        for i, j in ((0, 6), (1, 7)):
            commands.append({"tool": "create_segment", "points": [f"@cube.vertex{i + 1}", f"@cube.vertex{j + 1}"],
                             "label": names[i] + names[j]})
    return {"geometry_commands": commands,
            "canvas_confirmation": f"Đã dựng hình lập phương {cube_label} cạnh {float(length):g}"
                                   + (f" và hai đường chéo {names[0] + names[6]}, {names[1] + names[7]}." if diagonals else ".")}


_HORIZONTAL_PROJECTION = re.compile(
    rf"(?:trong (?:khong gian|he toa do) oxyz\s*[,;:]?\s*)?"
    rf"(?:hay )?(?:ve|dung) mat phang \(\s*(?P<plane>[a-z])\s*\)\s*:?\s*z\s*=\s*(?P<level>{_COORDINATE})"
    rf"[.,;]\s*(?:lay|chon|dat) (?:diem )?(?P<free>tu do )?(?P<source>[a-z])\s*"
    rf"\(\s*(?P<position>{_COORDINATE}(?:\s*[,;]\s*{_COORDINATE}){{2}})\s*\)"
    r"\s*[.,;]\s*(?:dung|ve) hinh chieu vuong goc (?P<foot>[a-z]) cua (?P=source)"
    r" len \(\s*(?P=plane)\s*\) va (?:ve )?doan (?:thang )?(?P=source)\s*(?P=foot)",
)


def plan_horizontal_projection(question, state):
    match = _HORIZONTAL_PROJECTION.fullmatch(" ".join(folded(question).split()).rstrip(".!?"))
    if not match:
        return None
    level = float(match["level"])
    position = [float(value) for value in re.split(r"[,;]", match["position"])]
    if match["source"] == match["foot"]:
        raise ContextError("Điểm nguồn và chân chiếu cần ký hiệu riêng.")
    x, y, _ = position
    if points_coincide(position, [x, y, level]):
        raise ContextError(f"Điểm {match['source'].upper()} đã nằm trên mặt phẳng nên đoạn chiếu có độ dài bằng 0.")

    objects = state.get("canvas_objects", {})
    registry = state.get("geometry_registry") or build_registry(objects)
    occupied = set(registry["point_labels"])
    names = NameManager()
    commands = []
    plane = f"({match['plane'].upper()})"
    plane_ref = next((key for key, obj in objects.items()
                      if obj["label"] == plane and obj.get("geometry_command", {}).get("tool") == "create_plane_from_normal"
                      and obj.get("normal") in ([0, 0, 1], [0, 0, -1]) and obj["origin"][2] == level), "@plane")
    if plane_ref == "@plane":
        commands.append({"tool": "create_plane_from_normal", "key": "plane", "label": plane,
                         "origin": [x, y, level], "normal": [0, 0, 1]})
    elif objects[plane_ref].get("hidden"):
        commands.append({"tool": "set_visibility", "objects": [plane_ref], "visible": True})
    refs, display = [], []
    for key, xyz in (("source", position), ("foot", [x, y, level])):
        proposed = match[key].upper()
        existing = [point for point in registry["points"].values() if points_coincide(point["coordinates"], xyz)]
        # An explicitly supplied location can reuse the same named point on a repeated request.
        point = next((point for point in existing if NameManager.key(point["label"]) == proposed), None)
        if point is None and existing:
            raise ContextError(f"Tọa độ của {proposed} đã được dùng bởi điểm {existing[0]['label']}.")
        if point and match["free"]:
            if key == "source":
                canvas = {"constraints": {}, **state, "canvas_objects": objects, "geometry_registry": registry}
                if point_mode(canvas, point["id"]) != "free":
                    raise ContextError(f"Điểm {proposed} tại tọa độ đã nêu đang bị ràng buộc. "
                                       "Hãy chọn tọa độ khác cho điểm tự do.")
            else:
                recipe = objects.get(point["id"], {}).get("geometry_command", {})
                if (recipe.get("tool"), recipe.get("points"), recipe.get("objects")) != (
                    "create_projection", refs[:1], [plane_ref]
                ):
                    raise ContextError(f"Điểm {proposed} đã có tại chân chiếu. Hãy chọn vị trí khác cho điểm nguồn.")
        label = point["label"] if point else names.drawing_point_label(proposed, occupied)
        occupied.add(label)
        refs.append(point["id"] if point else f"@{key}")
        display.append(label)
    if refs[0] == "@source":
        commands.append({"tool": "create_point", "key": "source", "label": display[0],
                         "coordinates": position, "fixed": not match["free"]})
    if refs[1] == "@foot":
        commands.append({"tool": "create_projection", "key": "foot", "label": display[1],
                         "points": refs[:1], "objects": [plane_ref]})
    commands.append({"tool": "create_segment", "label": "".join(display), "points": refs})
    return {"geometry_commands": commands,
            "canvas_confirmation": f"Đã vẽ mặt phẳng {plane}, chân chiếu {display[1]}({x:g}, {y:g}, {level:g}) "
                                   f"và đoạn {''.join(display)}."}


_ADJUSTABLE_SQUARE_PYRAMID = re.compile(
    rf"(?:hay )?(?:ve|dung|tao) hinh chop (?P<apex>[a-z])\s*\.\s*(?P<base>[a-z]{{4}})"
    rf" co day (?P=base) la hinh vuong canh(?: dai| bang|\s*=)?\s*(?P<side>{_COORDINATE})"
    r"[.,;]\s*goi (?P<center>[a-z]) la tam day[.,;]\s*"
    r"dinh (?P=apex) nam tren duong thang qua (?P=center) vuong goc voi day,?\s*"
    rf"co chieu cao ban dau (?P=apex)(?P=center)\s*=\s*(?P<height>{_COORDINATE})"
    r"[.,;]\s*cho phep thay doi chieu cao (?P=apex)(?P=center)"
    r"[.,;]\s*ve cac canh va duong cao (?P=apex)(?P=center)",
)


def plan_adjustable_square_pyramid(question, state):
    match = _ADJUSTABLE_SQUARE_PYRAMID.fullmatch(" ".join(folded(question).split()).rstrip(".!?"))
    if not match:
        return None
    side, height = float(match["side"]), float(match["height"])
    if not (side > 1e-6 and height > 1e-6):
        raise ContextError("Cạnh đáy và chiều cao ban đầu cần đủ lớn để dựng hình chóp.")
    requested = match["base"] + match["center"] + match["apex"]
    if len(set(requested)) != 6:
        raise ContextError("Hình chóp cần ký hiệu riêng cho từng đỉnh và tâm đáy.")
    registry = state.get("geometry_registry") or build_registry(state.get("canvas_objects", {}))
    occupied = set(registry["point_labels"])
    names = NameManager()
    labels = []
    for symbol in requested:
        label = names.drawing_point_label(symbol.upper(), occupied)
        labels.append(label)
        occupied.add(label)
    existing_x = [p["coordinates"][0] for p in registry["points"].values() if len(p["coordinates"]) == 3]
    left = max(existing_x) + side if existing_x else 0
    a, b, c, d = base = [f"@base{i}" for i in range(4)]
    center, apex = labels[4:]
    diagonal = labels[0] + labels[2]
    altitude = apex + center
    solid = apex + "." + "".join(labels[:4])
    commands = [
        {"tool": "create_point", "key": ref[1:], "label": label, "coordinates": xyz, "fixed": True}
        for ref, label, xyz in zip(base, labels, ([left, 0, 0], [left + side, 0, 0],
                                                 [left + side, side, 0], [left, side, 0]))
    ]
    commands.extend([
        {"tool": "create_midpoint", "key": "center", "label": center, "points": [a, c]},
        {"tool": "create_line", "key": "diagonal", "label": diagonal, "points": [a, c]},
        # AC and the vertical axis both lie in the plane with normal (1, -1, 0).
        {"tool": "create_perpendicular_line", "key": "axis", "points": ["@center"],
         "objects": ["@diagonal"], "normal": [1, -1, 0]},
        {"tool": "create_point_on_object", "key": "apex", "label": apex, "objects": ["@axis"], "t": height},
        {"tool": "create_pyramid", "label": solid, "points": [a, b, c, d, "@apex"]},
        {"tool": "create_segment", "label": altitude, "points": ["@apex", "@center"]},
        {"tool": "set_visibility", "objects": ["@diagonal"], "visible": False},
        {"tool": "set_visibility", "objects": ["@axis"], "visible": False},
    ])
    return {"geometry_commands": commands,
            "canvas_confirmation": f"Đã dựng hình chóp {solid} với cạnh đáy {side:g} và {altitude} = {height:g}. "
                                   f"Chọn hướng kéo «Trục Z» rồi kéo đỉnh {apex} để thay đổi chiều cao."}


_CIRCLE_TANGENT = re.compile(
    rf"(?:(?:hãy|hay)\s+)?(?:vẽ|ve|dựng|dung)\s+(?:đường tròn|duong tron)\s+(?:tâm|tam)\s+"
    rf"({_POINT_SYMBOL})\s*{_POSITION}\s*,?\s*(?:bán kính|ban kinh)\s*(?:r\s*=\s*)?({_COORDINATE})"
    rf"[.;,]\s*(?:lấy|lay|chọn|chon|đặt|dat)\s+(?:điểm|diem)\s+({_POINT_SYMBOL})"
    rf"\s+(?:trên đường tròn|tren duong tron)(?:\s+(?:này|nay))?\s*(?:[,.;]\s*|\s+)"
    rf"(?:(?:và|va|rồi|roi)\s+)?(?:vẽ|ve|dựng|dung|kẻ|ke)\s+(?:tiếp tuyến|tiep tuyen)"
    rf"(?:\s+({_POINT_SYMBOL}))?\s+(?:tại|tai)\s+(?:điểm\s+|diem\s+)?({_POINT_SYMBOL})[.!]?\s*",
    re.I,
)


def plan_circle_tangent(question, state):
    """Construct a 2D circle, a point on it, and a tangent at that point."""
    match = _CIRCLE_TANGENT.fullmatch(question.strip())
    if not match:
        return None
    center_label, raw_coordinates, raw_radius, point_label, tangent_label, at_label = match.groups()
    coordinates = [float(value) for value in re.split(r"[,;]", raw_coordinates)]
    if len(coordinates) != 2 or NameManager.key(point_label) != NameManager.key(at_label):
        return None
    radius = float(raw_radius)
    objects = state.get("canvas_objects") or {}
    registry = state.get("geometry_registry") or build_registry(objects)
    labels = NameManager()
    occupied = set(registry["point_labels"])
    commands = []

    centers = [ref for ref in point_candidates(center_label, registry)
               if registry["points"][ref]["coordinates"] == coordinates]
    if len(centers) > 1:
        raise ContextError(f"Có nhiều điểm {center_label} ở tọa độ đã cho. Hãy dùng ID của tâm đường tròn.")
    if centers:
        center = centers[0]
        center_label = registry["points"][center]["label"]
    else:
        center = "@center"
        center_label = labels.drawing_point_label(center_label, occupied)
        occupied.add(center_label)
        commands.append({"tool": "create_point", "key": "center", "label": center_label, "coordinates": coordinates})

    circles = [
        key for key, obj in objects.items() if obj.get("kind") == "circle" and obj.get("radius") == radius
        and obj.get("geometry_command", {}).get("points") == [center]
    ]
    if len(circles) > 1:
        raise ContextError(f"Có nhiều đường tròn tâm {center_label} cùng bán kính. Hãy nêu ID đường tròn.")
    circle = circles[0] if circles else "@circle"
    if not circles:
        commands.append({"tool": "create_circle", "key": "circle", "points": [center], "radius": radius})
    elif objects[circle].get("hidden"):
        commands.append({"tool": "set_visibility", "objects": [circle], "visible": True})

    point = next((key for key, obj in objects.items() if obj.get("label") == point_label
                  and obj.get("geometry_command", {}).get("tool") == "create_point_on_circle"
                  and obj["geometry_command"].get("objects") == [circle]), None)
    if point is None:
        point = "@point"
        point_label = labels.drawing_point_label(point_label, occupied)
        existing_positions = [entry["coordinates"] for entry in registry["points"].values()]
        x, y = coordinates
        angle = 0
        if 0 < radius <= 1e9:
            for angle in range(360):
                candidate = [x + radius * cos(radians(angle)), y + radius * sin(radians(angle))]
                if not any(points_coincide(candidate, existing) for existing in existing_positions):
                    break
            else:
                raise ContextError("Không tìm được vị trí minh họa phân biệt cho điểm trên đường tròn.")
        commands.append({"tool": "create_point_on_circle", "key": "point", "label": point_label,
                         "objects": [circle], "angle": angle})
    elif objects[point].get("hidden"):
        commands.append({"tool": "set_visibility", "objects": [point], "visible": True})

    tangent = next((obj for obj in objects.values() if obj.get("geometry_command", {}).get("tool") == "create_tangent"
                    and obj["geometry_command"].get("points") == [point]
                    and obj["geometry_command"].get("objects") == [circle]
                    and (tangent_label is None or obj["label"] == tangent_label)), None)
    if tangent is None:
        commands.append({"tool": "create_tangent", "points": [point], "objects": [circle],
                         **({"label": tangent_label} if tangent_label else {})})
    elif tangent.get("hidden"):
        commands.append({"tool": "set_visibility", "objects": [tangent["id"]], "visible": True})
    named = f" {tangent_label}" if tangent_label else ""
    confirmation = f"Đã dựng đường tròn tâm {center_label} và tiếp tuyến{named} tại điểm {point_label}."
    return {"geometry_commands": commands, "canvas_confirmation": confirmation} if commands else {
        "canvas_confirmation": confirmation,
    }


def plan_triangle_altitudes(question, state):
    """Compose existing Geometry Commands for the altitudes of a named triangle."""
    text = " ".join(folded(question).split()).rstrip(".!?")
    triangle = r"([a-z](?:\d+|')?)\s*([a-z](?:\d+|')?)\s*([a-z](?:\d+|')?)"
    altitudes = r"(?:ve|dung|ke)\s+(?:ba|3)\s+(?:doan\s+)?duong cao\s+va\s+(?:(?:ve|dung|xac dinh)\s+)?truc tam(?:\s+([a-z](?:\d+|')?))?"
    draw = re.fullmatch(
        rf"(?:hay )?(?:ve|dung|tao) (them )?(?:(?:mot) )?tam giac {triangle}(?: bat ky)?"
        rf"(?:[.;,]\s*|\s+(?:(?:roi|sau do|va)\s+)?){altitudes}", text,
    )
    if draw:
        extra, first, second, third, center_label = draw.groups()
    else:
        existing = re.fullmatch(rf"(?:hay )?{altitudes} cua tam giac {triangle}", text)
        if not existing:
            return None
        center_label, first, second, third = existing.groups()
        extra = False
    names = [first.upper(), second.upper(), third.upper()]
    center_label = center_label.upper() if center_label else "H"
    if len(set(names)) != 3:
        raise ContextError("Tam giác cần ba đỉnh có ký hiệu khác nhau.")

    objects = state.get("canvas_objects") or {}
    registry = state.get("geometry_registry") or build_registry(objects)
    named_triangles = {}
    for key, obj in registry["objects"].items():
        bindings = {NameManager.key(label): ref for label, ref in obj["point_ids"].items()}
        if obj["kind"] == "polygon" and obj["dimension"] == "2d" and bindings.keys() == set(names):
            named_triangles[key] = [bindings[label] for label in names]
    if extra:
        named_triangles.clear()
    if len(named_triangles) > 1:
        selected = set(state.get("selected_object_ids", [])) & named_triangles.keys()
        if len(selected) != 1:
            raise ContextError(f"Có nhiều tam giác {''.join(names)}. Hãy chọn tam giác cần dựng đường cao.")
        selected_id, = selected
        named_triangles = {selected_id: named_triangles[selected_id]}
    if not named_triangles and not draw:
        raise ContextError(f"Không tìm thấy tam giác {''.join(names)} trên Canvas.")

    commands = []
    occupied = set(registry["point_labels"])
    labels = NameManager()
    if named_triangles:
        vertices = next(iter(named_triangles.values()))
    else:
        positions = [point["coordinates"] for point in registry["points"].values() if len(point["coordinates"]) == 2]
        left = max((xy[0] for xy in positions), default=-4) + 4
        # Use an illustrative scalene triangle with no right angle.
        coords = [(left, 0), (left + 6, 0), (left + 2, 4)]
        vertices = ["@v0", "@v1", "@v2"]
        for i, (label, position) in enumerate(zip(names, coords)):
            names[i] = labels.drawing_point_label(label, occupied)
            occupied.add(names[i])
            commands.append({"tool": "create_point", "key": f"v{i}", "label": names[i], "coordinates": list(position)})
        commands.append({"tool": "create_triangle", "points": vertices, "label": "".join(names)})

    right_vertex = None
    if named_triangles:
        points = [registry["points"][ref]["coordinates"] for ref in vertices]
        for i, (x, y) in enumerate(points):
            (a, b), (c, d) = [p for j, p in enumerate(points) if j != i]
            if abs((a - x) * (c - x) + (b - y) * (d - y)) <= 1e-12:
                right_vertex = i
                break

    def set_visibility(ref, visible):
        commands.append({"tool": "set_visibility", "objects": [ref], "visible": visible})

    def find_recipe(tool, points=(), supports=()):
        for obj in objects.values():
            recipe = obj.get("geometry_command", {})
            if recipe.get("tool") != tool or tuple(recipe.get("objects", ())) != tuple(supports):
                continue
            previous = tuple(recipe.get("points", ()))
            reversible = tool in {"create_line", "create_segment", "mark_right_angle"}
            if previous == tuple(points) or (reversible and previous == tuple(reversed(points))):
                return obj
        return None

    def reference(tool, key, *, points=(), supports=(), visible=True, **fields):
        if obj := find_recipe(tool, points, supports):
            if visible and obj.get("hidden"):
                set_visibility(obj["id"], True)
            return obj["id"]
        commands.append({
            "tool": tool, "key": key, **({"points": list(points)} if points else {}),
            **({"objects": list(supports)} if supports else {}), **fields,
        })
        alias = f"@{key}"
        if not visible:
            set_visibility(alias, False)
        return alias

    feet = []
    marked_feet = set()
    legacy_heights = set()
    for i, vertex in enumerate(vertices):
        opposite = [ref for j, ref in enumerate(vertices) if j != i]
        support = reference("create_line", f"side{i}", points=opposite, visible=False)
        label = f"Đường cao từ {names[i]}"
        if (legacy := find_recipe("create_perpendicular_line", [vertex], [support])) and legacy["label"] == label:
            legacy_heights.add(legacy["id"])
            if not legacy.get("hidden"):
                set_visibility(legacy["id"], False)
        if right_vertex is not None and i != right_vertex:
            foot = vertices[right_vertex]
        else:
            foot_label = labels.allocate(occupied | {center_label})
            foot = reference("create_projection", f"foot{i}", points=[vertex], supports=[support],
                             label=foot_label, show_extension=True)
            if foot.startswith("@"):
                occupied.add(foot_label)
        feet.append(foot)
        reference("create_segment", f"height{i}", points=[vertex, foot], label=label)
        if foot not in marked_feet:
            side_point = next(ref for ref in opposite if ref != foot)
            reference("mark_right_angle", f"square{i}", points=[vertex, foot, side_point])
            marked_feet.add(foot)

    intersection_points = [vertices[0], feet[0], vertices[1], feet[1]]
    center = find_recipe("create_intersection", intersection_points)
    if center is None and len(legacy_heights) >= 2:
        center = next((obj for obj in objects.values()
                       if obj.get("geometry_command", {}).get("tool") == "create_line_intersection"
                       and set(obj["geometry_command"].get("objects", ())) <= legacy_heights
                       and len(obj["geometry_command"].get("objects", ())) == 2), None)
    confirmation = f"Đã dựng ba đoạn đường cao và đánh dấu góc vuông của tam giác {''.join(names)}."
    if center:
        if center.get("hidden"):
            set_visibility(center["id"], True)
        confirmation += f" Trực tâm là điểm {center['label']}."
    elif right_vertex is not None:
        confirmation += f" Trực tâm {center_label} trùng với đỉnh {names[right_vertex]}."
    else:
        center_label = labels.drawing_point_label(center_label, occupied)
        commands.append({"tool": "create_intersection", "points": intersection_points, "label": center_label})
        confirmation += f" Trực tâm là điểm {center_label}."
    if not commands:
        # An already constructed diagram needs no new geometry.
        return {"canvas_confirmation": confirmation}
    return {"geometry_commands": commands, "canvas_confirmation": confirmation}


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
