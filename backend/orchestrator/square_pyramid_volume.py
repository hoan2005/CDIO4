"""Plan a square pyramid with a vertex altitude and a symbolic volume."""

import re
import unicodedata

from geometry_validator.constraint_dispatcher import ConstraintDispatcher


_REQUEST = re.compile(
    r"(?:hay )?ve hinh chop (?P<apex>[a-z])\s*\.\s*(?P<base>[a-z]{4})"
    r"\s*,?\s*(?:trong do |co )?day(?: (?P=base))? la hinh vuong"
    r"\s*(?:,\s*(?:va )?|va )(?P<altitude>[a-z]{2}) vuong goc(?: voi)? "
    r"(?:mat phang day(?: \(?(?P=base)\)?)?|day|(?:mat phang )?\((?P=base)\))"
    r"\s*[.,;]?\s*(?:hay )?tinh the tich(?: hinh chop)? theo canh day (?P<side>[a-z])"
    r" va chieu cao (?P<height>[a-z])[.!]?"
)


def plan_square_pyramid_volume(question: str, state: dict, point_names: set[str]) -> dict | None:
    folded = unicodedata.normalize("NFD", question.casefold().replace("đ", "d"))
    normalized = " ".join("".join(char for char in folded if not unicodedata.combining(char)).split())
    match = _REQUEST.fullmatch(normalized)
    if not match:
        return None

    apex = match["apex"].upper()
    base = list(match["base"].upper())
    altitude = set(match["altitude"].upper())
    side, height = match.group("side", "height")
    if len(set(base)) != 4 or apex in base or apex not in altitude or len(altitude) != 2 or side == height:
        return None
    foot, = altitude - {apex}
    if foot not in base:
        return None

    a, b, c, _ = base
    constraints = [
        {"type": "parallelogram", "points": base},
        {"type": "perpendicular_lines", "line_1": [a, b], "line_2": [b, c]},
        {"type": "equal_length", "segment_1": [a, b], "segment_2": [b, c]},
        {"type": "perpendicular_line_plane", "line": [apex, foot], "plane": base},
    ]
    already_drawn = False
    existing_checks = []
    if point_names.intersection([apex, *base]):
        dispatcher = ConstraintDispatcher()
        for obj in (state.get("canvas_objects") or {}).values():
            if not isinstance(obj, dict) or obj.get("kind") != "pyramid" or obj.get("apex_name") != apex:
                continue
            if set(obj.get("base_order") or []) != set(base):
                continue
            checks = dispatcher.validate_many(constraints, obj.get("vertices") or {}, allow_llm=False)
            if all(check["status"] == "verified" for check in checks):
                already_drawn = True
                existing_checks = checks
                break
        if not already_drawn:
            return None

    # Illustrative coordinates. The calculation uses the symbolic dimensions.
    coordinates = dict(zip(base, ([0, 0, 0], [4, 0, 0], [4, 4, 0], [0, 4, 0])))
    coordinates[apex] = [*coordinates[foot][:2], 3]
    foot_side = base[(base.index(foot) + 1) % len(base)]
    pyramid = f"{apex}.{''.join(base)}"
    height_segment = f"{apex}{foot}"
    area_claim = rf"$S_{{{''.join(base)}}}={side}^2$"
    volume_claim = rf"$V=\dfrac{{{side}^2 {height}}}{{3}}$"
    content = (
        f"Đáy ${''.join(base)}$ là hình vuông cạnh ${side}$, nên {area_claim}."
        f"\n\nVì ${height_segment}$ vuông góc với mặt phẳng đáy, chiều cao của hình chóp "
        f"${pyramid}$ là ${height_segment}={height}$."
        "\n\nThể tích hình chóp bằng một phần ba tích của diện tích đáy và chiều cao."
        f" Vậy **{volume_claim}**."
    )
    tasks = []
    if not already_drawn:
        tasks.extend([
            {"id": "pyramid", "operation": "draw_pyramid", "domain": "geometry", "input": {
                "label": f"Hình chóp {pyramid}", "vertices": [apex, *base], "base_order": base,
                "apex_name": apex, "coordinates": coordinates,
                "constraints": constraints,
                "measurement_labels": [
                    {"kind": "length", "points": [a, b], "text": side},
                    {"kind": "length", "points": [apex, foot], "text": height},
                ],
            }},
            {"id": "height_angle", "operation": "draw_angle", "domain": "geometry",
             "depends_on": ["pyramid"], "input": {"points": [apex, foot, foot_side], "right_angle": True}},
        ])
    tasks.append({
        "id": "volume", "operation": "answer", "domain": "geometry",
        "depends_on": [] if already_drawn else ["pyramid"], "input": {"question": question},
    })
    return {
        "problem_type": "geometry",
        "domains": ["geometry"],
        "needs_visual": True,
        "visual_dimension": "3d",
        "needs_symbolic_compute": True,
        "tasks": tasks,
        "_local_answer": {
            "content": content,
            "geometry_checks": existing_checks,
            "checks": [
                {"claim": area_claim, "label": f"Diện tích đáy {''.join(base)}",
                 "type": "identity", "input": {"left": f"{side}*{side}", "right": f"{side}^2"}},
                {"claim": volume_claim, "label": f"Thể tích hình chóp {pyramid}", "type": "pyramid_volume", "input": {
                    "base_area": f"{side}^2", "height": height, "expected": f"{side}^2*{height}/3",
                }},
            ],
        },
    }
