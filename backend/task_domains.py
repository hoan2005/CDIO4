"""Canonical domains shared by the planner and the execution controller."""

MATH_DOMAINS = frozenset({
    "algebra", "calculus", "probability", "statistics",
    "linear_algebra", "discrete_math", "numerical_math",
})
EXECUTION_DOMAINS = MATH_DOMAINS | {"geometry"}

_SKILL_DOMAINS = {
    "plane_geometry": "geometry",
    "spatial_geometry": "geometry",
    "cube": "geometry",
    "pyramid": "geometry",
    "projection": "geometry",
    "construction": "geometry",
    "canvas": "geometry",
    "graphs": "calculus",
    "algebra_expressions": "algebra",
    "equations": "algebra",
    "inequalities": "algebra",
    "sequences": "algebra",
    "counting_probability": "probability",
}


def normalize_domain(value: object) -> str:
    if not isinstance(value, str):
        return ""
    name = value.strip().lower().replace("-", "_")
    return _SKILL_DOMAINS.get(name, name)
