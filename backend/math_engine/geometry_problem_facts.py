"""Answer elementary triangle area requests from explicitly supplied measurements."""

import re

import sympy as sp


_AREA_REQUEST = re.compile(
    r"(?i:(?:hãy )?tính diện tích tam giác)\s+([A-Z]{3})"
    r"(?P<given_only>(?i:\s+dựa trên (?:các )?dữ kiện(?: của đề bài)?))?[.!? ]*"
)
_LENGTH = re.compile(r"(?<!\w)([A-Z]{2})\s*=\s*(\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?)(?!\d|[.,]\d|/)")


def triangle_area_from_givens(question, givens, *, require_given_phrase=False):
    """Return a local explanation when no layout coordinates are needed."""
    match = _AREA_REQUEST.fullmatch(question.strip())
    if not match or len(set(match[1])) != 3 or require_given_phrase and not match["given_only"]:
        return None
    triangle = match[1]
    letters = set(triangle)
    facts = "\n".join(dict.fromkeys([*givens, question]))
    sides = {}
    for measurement in _LENGTH.finditer(facts):
        edge = "".join(sorted(measurement[1]))
        if len(set(edge)) != 2 or not set(edge) <= letters:
            continue
        # Leave units and expressions outside this elementary numeric case to the normal solver.
        tail = facts[measurement.end():]
        if re.match(r"\s*(?:[+*/^−-]|\\|[a-zA-Z](?![\wÀ-ỹ]))", tail) or re.match(r"\s*(?:mm|cm|dm|m|km)\b", tail):
            return None
        try:
            length = sp.Rational(measurement[2].replace(",", ".").replace(" ", ""))
        except (ValueError, ZeroDivisionError):
            return None
        if length <= 0 or edge in sides and sides[edge] != length:
            return None
        sides[edge] = length

    for right in re.finditer(r"(?i:tam giác)\s+([A-Z]{3})\s+(?i:vuông tại)\s+([A-Z])(?!\w)", facts):
        if set(right[1]) != letters or right[2] not in letters:
            continue
        legs = ["".join(sorted((right[2], name))) for name in triangle if name != right[2]]
        if all(leg in sides for leg in legs):
            a, b = (sides[leg] for leg in legs)
            if len(sides) == 3:
                hypotenuse = next(value for edge, value in sides.items() if edge not in legs)
                if a**2 + b**2 != hypotenuse**2:
                    return "Các độ dài đã cho mâu thuẫn với điều kiện tam giác vuông."
            result = sp.latex(a * b / 2)
            return (
                f"Tam giác ${triangle}$ vuông tại ${right[2]}$ theo đề bài. "
                rf"Diện tích là $S=\dfrac{{{legs[0]}\cdot {legs[1]}}}{{2}}"
                rf"=\dfrac{{{sp.latex(a)}\cdot {sp.latex(b)}}}{{2}}={result}$."
            )
    if len(sides) == 3:
        a, b, c = sorted(sides.values())
        if a + b <= c:
            return "Ba độ dài đã cho chưa tạo thành một tam giác."
        p = (a + b + c) / 2
        area = sp.sqrt(p * (p - a) * (p - b) * (p - c))
        return (
            rf"Theo ba cạnh đã cho, nửa chu vi là $p={sp.latex(p)}$. "
            rf"Áp dụng công thức Heron, diện tích là $S={sp.latex(area)}$."
        )
    if len(sides) == 2 and not re.search(r"vuông|góc|đường cao|đáy|cân|đều|\\perp|⟂", facts, re.I):
        return (
            f"Chưa đủ dữ kiện để tính diện tích tam giác ${triangle}$ chỉ từ hai cạnh đã cho. "
            "Cần thêm góc xen giữa, chiều cao tương ứng hoặc cạnh còn lại."
        )
    if not sides and not re.search(r"\d", facts):
        return (
            f"Chưa đủ dữ kiện để tính diện tích tam giác ${triangle}$. "
            "Bạn hãy bổ sung độ dài đáy và chiều cao tương ứng, hoặc các dữ kiện tương đương."
        )
    return None
