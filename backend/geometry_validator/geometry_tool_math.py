"""Deterministic numerical constructions and Canvas projections for Geometry Command."""
from math import acos, asin, atan2, cos, degrees, pi, radians, sin, sqrt

import numpy as np

from math_engine.draw.function_graph import FunctionGraph, X, _roots, draw_area_between, draw_function

from .construction_solver import ConstructionSolver

EPS = 1e-8
SOLVER = ConstructionSolver()


class GeometryCommandError(ValueError):
    def __init__(self, code, message, index=None):
        super().__init__(message)
        self.code = code
        self.index = index

    def detail(self):
        return {"code": self.code, "message": str(self), "command_index": self.index}


def require(condition, message, code="degenerate_geometry"):
    if not condition:
        raise GeometryCommandError(code, message)


def norm(vector):
    return float(np.linalg.norm(vector))


def unit(vector):
    length = norm(vector)
    require(length > EPS, "Cần một phương khác vector không hoặc các điểm phân biệt.")
    return vector / length


def vector(command, key, dimension):
    values = np.array(command[key], dtype=float)
    require(len(values) == dimension, f"{key} cần {dimension} thành phần.", "dimension_mismatch")
    return values


def perpendicular(vector_2d):
    return np.array([-vector_2d[1], vector_2d[0]])


def angle(u, v, acute=False):
    cosine = float(np.dot(unit(u), unit(v)))
    return degrees(acos(np.clip(abs(cosine) if acute else cosine, -1, 1)))


def reject_no_solution(message):
    raise GeometryCommandError("no_unique_solution", message)


def solve_point(operation, points, **params):
    names = [f"P{i}" for i in range(len(points))]
    result = SOLVER.solve({
        "coordinates": dict(zip(names, [p.tolist() for p in points])),
        "constructions": {"R": {"construct": operation, "depends_on": names, "params": params}},
    })
    if not result["success"]:
        reject_no_solution("; ".join(result["errors"]))
    return np.array(result["computed_points"]["R"])


def as_line(obj):
    a, b = np.array(obj["points"], dtype=float)
    unit(b - a)
    return a, b - a


def as_plane(obj):
    coords = obj.get("coordinates") or {}
    return np.array(obj.get("origin", coords.get("origin")), dtype=float), unit(np.array(
        obj.get("normal", coords.get("normal")), dtype=float
    ))


def ensure_extent(obj, query, *, clamp=False):
    a, u = as_line(obj)
    t = float(np.dot(query - a, u) / np.dot(u, u))
    lower, upper = line_bounds(obj)
    if clamp:
        t = np.clip(t, lower, upper)
    else:
        require(lower - EPS <= t <= upper + EPS, "Điểm nằm ngoài phạm vi của đoạn hoặc tia.", "no_unique_solution")
    return a + t * u


def line_bounds(obj):
    return {"infinite": (-np.inf, np.inf), "ray": (0, np.inf)}.get(obj.get("extent"), (0, 1))


def projection(p, obj, clamp=False):
    if obj["kind"] == "plane":
        a, n = as_plane(obj)
        return p - np.dot(p - a, n) * n
    if clamp:
        return ensure_extent(obj, p, clamp=True)
    a, u = as_line(obj)
    return a + np.dot(p - a, u) / np.dot(u, u) * u


def line(a, b, extent="infinite", **style):
    unit(b - a)
    return {"kind": "line", "points": [a.tolist(), b.tolist()], "extent": extent, **style}


def point(p):
    return {"kind": "point", "position": p.tolist()}


def plane(origin, normal):
    return {"kind": "plane", "origin": origin.tolist(), "normal": unit(normal).tolist()}


def polygon_area(points):
    coordinates = np.stack(points)
    shifted = coordinates - coordinates[0]
    rolled = np.roll(shifted, -1, axis=0)
    if coordinates.shape[1] == 2:
        return abs(float(shifted[:, 0] @ rolled[:, 1] - shifted[:, 1] @ rolled[:, 0])) / 2
    return norm(np.cross(shifted, rolled).sum(axis=0)) / 2


def planar_basis(points):
    a, b, *rest = points
    u = unit(b - a)
    if len(a) == 2:
        return u, perpendicular(u), None
    n = next((cross for p in rest if norm(cross := np.cross(u, p - a)) > EPS), None)
    require(n is not None, "Các đỉnh thẳng hàng.")
    n = unit(n)
    require(all(abs(np.dot(p - a, n)) <= EPS for p in rest), "Các đỉnh phải cùng mặt phẳng.")
    return u, np.cross(n, u), n


def polygon(points):
    u, v, _ = planar_basis(points)
    flat = np.array([[np.dot(p - points[0], u), np.dot(p - points[0], v)] for p in points])
    pairs = list(zip(flat, np.roll(flat, -1, axis=0)))
    require(polygon_area(points) > EPS, "Đa giác phải có diện tích dương.")
    for i, (a, b) in enumerate(pairs):
        unit(b - a)
        for j in range(i + 2, len(pairs)):
            if i == 0 and j == len(pairs) - 1:
                continue
            c, d = pairs[j]
            if (np.all(np.maximum(a, b) + EPS >= np.minimum(c, d))
                    and np.all(np.maximum(c, d) + EPS >= np.minimum(a, b))
                    and (perpendicular(b - a) @ (c - a)) * (perpendicular(b - a) @ (d - a)) <= EPS**2
                    and (perpendicular(d - c) @ (a - c)) * (perpendicular(d - c) @ (b - c)) <= EPS**2):
                require(False, "Cạnh của đa giác tự giao hoặc đỉnh bị lặp.")
    return {"kind": "polygon", "vertex_positions": [p.tolist() for p in points]}


def named_polygon(tool, command, a, b):
    u = unit(b - a)
    v = perpendicular(u) * (1 if command["side"] == "left" else -1)
    length = norm(b - a)
    if tool == "create_right_triangle":
        return polygon([a, b, a + v * command["length"]])
    if tool == "create_isosceles_triangle":
        return polygon([a, b, (a + b) / 2 + v * command["length"]])
    if tool in {"create_square", "create_rectangle"}:
        offset = v * command.get("length", length)
        return polygon([a, b, b + offset, a + offset])
    if tool in {"create_parallelogram", "create_rhombus", "create_trapezoid"}:
        theta = radians(command["angle"])
        offset = (u * cos(theta) + v * sin(theta)) * command.get("length", length)
        return polygon([a, b, a + offset + u * command.get("top_length", length), a + offset])
    sides = command.get("sides", 3)
    vertices = [a, b]
    for i in range(1, sides - 1):
        theta = 2 * pi * i / sides
        vertices.append(vertices[-1] + length * (u * cos(theta) + v * sin(theta)))
    return polygon(vertices)


def circle(center, radius, normal=None):
    require(radius > EPS, "Bán kính đường tròn phải dương.")
    obj = {"kind": "circle", "center": center.tolist(), "radius": float(radius)}
    if normal is not None:
        obj.update(kind="space_circle", normal=unit(normal).tolist())
        u = normal_basis(normal)
        obj["paths"] = circle_path(center, u, np.cross(unit(normal), u), radius, 2 * pi)
    return obj


def circle_path(center, u, v, radius, sweep):
    return [[(center + radius * (cos(t) * u + sin(t) * v)).tolist()
             for t in np.linspace(0, sweep, 97)]]


def normal_basis(normal):
    normal = unit(normal)
    axis = np.eye(3)[int(np.argmin(np.abs(normal)))]
    return unit(np.cross(normal, axis))


def circumcircle(points):
    a, b, c = points
    u, v, n = planar_basis(points)
    d, e = b - a, c - a
    xy = np.linalg.solve([[d @ u, d @ v], [e @ u, e @ v]], [d @ d / 2, e @ e / 2])
    offset = xy[0] * u + xy[1] * v
    return circle(a + offset, norm(offset), n)


def incircle(points):
    polygon(points)
    lengths = [norm(points[(i + 1) % 3] - points[(i + 2) % 3]) for i in range(3)]
    perimeter = sum(lengths)
    center = sum(p * weight for p, weight in zip(points, lengths)) / perimeter
    return circle(center, 2 * polygon_area(points) / perimeter)


def polyhedron(kind, base, top, height):
    polygon(base)
    require(abs(height) > EPS, "Chiều cao khối hình phải dương.")
    return {"kind": kind, "vertex_positions": [p.tolist() for p in [*base, *top]],
            "height": abs(float(height)), "base_area": polygon_area(base)}


def validate_cube_vertices(obj):
    """Check the three equal perpendicular axes and their eight vertex sums."""
    vertices = obj.get("vertices", {})
    order = [*obj.get("base_order", []), *obj.get("top_order", [])] or list(vertices)
    if len(order) != 8 or any(name not in vertices for name in order):
        raise GeometryCommandError("degenerate_geometry", "Hình lập phương cần đủ tám đỉnh.")
    coordinates = np.asarray([vertices[name] for name in order], dtype=float)
    require(coordinates.shape == (8, 3), "Tọa độ hình lập phương phải có ba chiều.")
    offsets = coordinates - coordinates[0]
    u, v, w = offsets[[1, 3, 4]]
    axes = np.array([u, v, w])
    length = norm(u)
    require(length > EPS, "Cạnh lập phương phải có độ dài dương.")
    normalized = axes / length
    expected = np.array([np.zeros(3), u, u + v, v, w, u + w, u + v + w, v + w])
    require(np.allclose(normalized @ normalized.T, np.eye(3), rtol=0, atol=1e-7)
            and np.allclose((offsets - expected) / length, 0, rtol=0, atol=1e-7),
            "Các đỉnh không tạo thành hình lập phương với ba trục vuông góc và các cạnh bằng nhau.",
            "constraint_violation")


def polyhedron_vertices(solid):
    vertices = solid.get("vertices") or {}
    require(isinstance(vertices, dict) and len(vertices) >= 4, "Cần đủ đỉnh của khối đa diện.")
    labels = list(vertices)
    base = solid.get("base_order") or labels[:len(labels) // 2]
    top = solid.get("top_order") or labels[len(base):]
    return {label: np.array(value, dtype=float) for label, value in vertices.items()}, base, top


def solid_section(solid, plane_obj):
    vertices, base, top = polyhedron_vertices(solid)
    base_points = [np.array(vertices[key], dtype=float) for key in base]
    _, _, base_normal = planar_basis(base_points)
    sides = np.roll(base_points, -1, axis=0) - base_points
    turns = np.cross(sides, np.roll(sides, -1, axis=0)) @ base_normal
    require(np.all(turns >= -EPS) or np.all(turns <= EPS), "Thiết diện hiện yêu cầu đáy lồi.")
    edges = list(zip(base, base[1:] + base[:1]))
    if solid["kind"] == "pyramid":
        edges += [(label, solid["apex_name"]) for label in base]
    else:
        edges += list(zip(top, top[1:] + top[:1])) + list(zip(base, top))
    origin, n = as_plane(plane_obj)
    hits = []

    def add(hit):
        if all(norm(hit - p) > EPS for p in hits):
            hits.append(hit)

    for start, end in edges:
        a, b = vertices[start], vertices[end]
        da, db = np.dot(a - origin, n), np.dot(b - origin, n)
        if abs(da) <= EPS:
            add(a)
        if abs(db) <= EPS:
            add(b)
        if da * db < -EPS**2:
            add(a + (b - a) * da / (da - db))
    require(len(hits) >= 3, "Mặt phẳng không cắt thành đa giác có diện tích.", "no_unique_solution")
    center = np.mean(hits, axis=0)
    u = unit(hits[0] - center)
    v = np.cross(n, u)
    hits.sort(key=lambda p: atan2(np.dot(p - center, v), np.dot(p - center, u)))
    return polygon(hits)


def paths(paths_list):
    return {"kind": "paths", "paths": paths_list}


def selected_intersection(candidates, command):
    index = command.get("index", 0)
    require(candidates and index < len(candidates) and (len(candidates) == 1 or "index" in command),
            "Không có giao điểm đã chọn hoặc cần chọn một trong hai giao điểm.", "no_unique_solution")
    return point(candidates[index])


def circle_intersections(command, objects):
    first, second = objects
    center = np.array(second["center"])
    radius = second["radius"]
    if first["kind"] == "line":
        a, u = as_line(first)
        direction = unit(u)
        foot = projection(center, first)
        height_squared = radius**2 - norm(foot - center)**2
        require(height_squared >= -EPS, "Đường thẳng không cắt đường tròn.", "no_unique_solution")
        distance = sqrt(max(0, height_squared))
        offsets = [0] if distance <= EPS else [-distance, distance]
        candidates = []
        for offset in offsets:
            hit = foot + offset * direction
            t = (hit - a) @ u / (u @ u)
            extent = first.get("extent", "segment")
            if extent == "infinite" or (t >= -EPS and (extent == "ray" or t <= 1 + EPS)):
                candidates.append(hit)
        return selected_intersection(candidates, command)
    a = np.array(first["center"])
    r = first["radius"]
    distance = norm(center - a)
    require(distance > EPS and abs(r - radius) - EPS <= distance <= r + radius + EPS,
            "Hai đường tròn không có giao điểm hữu hạn xác định.", "no_unique_solution")
    u = unit(center - a)
    t = (r*r - radius*radius + distance*distance) / (2 * distance)
    h = sqrt(max(0, r*r - t*t))
    middle = a + t * u
    candidates = [middle] if h <= EPS else [middle + h * perpendicular(u), middle - h * perpendicular(u)]
    return selected_intersection(candidates, command)


def compute(command, p, o, dim):
    tool = command["tool"]
    if tool == "create_point":
        return point(vector(command, "coordinates", dim))
    if tool == "create_midpoint":
        unit(p[1] - p[0])
        return point(solve_point("midpoint", p))
    if tool == "create_centroid":
        polygon(p)
        return point(np.mean(p, axis=0))
    if tool in {"create_intersection", "create_line_intersection"}:
        if o:
            a, u = as_line(o[0])
            b, v = as_line(o[1])
            p = [a, a + u, b, b + v]
        hit = solve_point("line_intersection", p)
        for obj in o:
            ensure_extent(obj, hit)
        return point(hit)
    if tool in {"intersect_line_circle", "intersect_circles"}:
        return circle_intersections(command, o)
    if tool == "create_point_on_object":
        a, u = as_line(o[0])
        return point(ensure_extent(o[0], a + command["t"] * u))
    if tool == "create_point_on_circle":
        center = np.array(o[0]["center"])
        theta = radians(command["angle"])
        if dim == 2:
            u, v = np.eye(2)
        else:
            n = np.array(o[0]["normal"])
            u = normal_basis(n)
            v = np.cross(n, u)
        return point(center + o[0]["radius"] * (cos(theta) * u + sin(theta) * v))
    if tool == "create_projection":
        return point(projection(p[0], o[0]))
    if tool in {"create_segment", "create_line", "create_ray", "create_vector"}:
        extent = {"create_line": "infinite", "create_ray": "ray"}.get(tool, "segment")
        return line(*p, extent, arrow=tool == "create_vector")
    if tool == "create_segment_with_length":
        return line(p[0], p[0] + command["length"] * unit(vector(command, "direction", dim)), "segment")
    if tool in {"create_parallel_line", "create_perpendicular_line"}:
        origin, u = as_line(o[0])
        u = unit(u)
        if tool == "create_parallel_line":
            require(norm(p[0] - projection(p[0], o[0])) > EPS,
                    "Điểm nằm trên đường đã cho, không có đường song song phân biệt.", "no_unique_solution")
        if tool == "create_perpendicular_line":
            if dim == 2:
                u = perpendicular(u)
            else:
                if "normal" not in command:
                    reject_no_solution("Cần pháp tuyến mặt phẳng tham chiếu để dựng đường vuông góc 3D.")
                n = unit(vector(command, "normal", dim))
                require(abs(n @ u) <= EPS and abs((p[0] - origin) @ n) <= EPS,
                        "Đường tham chiếu và điểm đã chọn phải cùng nằm trong mặt phẳng dựng.")
                u = unit(np.cross(n, u))
        return line(p[0], p[0] + u)
    if tool == "create_perpendicular_bisector":
        mid = solve_point("midpoint", p)
        return line(mid, mid + perpendicular(unit(p[1] - p[0])))
    if tool == "create_angle_bisector":
        return line(p[1], solve_point("angle_bisector", p))
    if tool == "create_tangent":
        center = np.array(o[0]["center"])
        radius = o[0]["radius"]
        radial = p[0] - center
        normal = np.array(o[0]["normal"]) if dim == 3 else None
        if normal is not None:
            require(abs(radial @ normal) <= EPS, "Điểm cần nằm trong mặt phẳng đường tròn.")
        if abs(norm(radial) - radius) <= EPS:
            u = perpendicular(unit(radial)) if dim == 2 else unit(np.cross(normal, radial))
            return line(p[0], p[0] + u)
        require(norm(radial) > radius, "Điểm trong đường tròn không có tiếp tuyến thực.", "no_unique_solution")
        if "side" not in command:
            reject_no_solution("Cần chọn một trong hai nhánh tiếp tuyến.")
        params = {"radius": radius, "which": command["side"]}
        if normal is not None:
            params["plane_normal"] = normal.tolist()
        return line(p[0], solve_point("tangent_point", [center, p[0]], **params))
    if tool in {"create_polygon", "create_triangle"}:
        return polygon(p)
    if tool in NAMED_POLYGONS:
        return named_polygon(tool, command, *p)
    if tool in {"create_circle", "create_circle_through_point"}:
        normal = None
        if dim == 3:
            if "normal" not in command:
                reject_no_solution("Cần pháp tuyến để xác định mặt phẳng đường tròn 3D.")
            normal = unit(vector(command, "normal", dim))
            if len(p) == 2:
                require(abs((p[1] - p[0]) @ normal) <= EPS, "Điểm phải nằm trên mặt phẳng đường tròn.")
        radius = command["radius"] if len(p) == 1 else norm(p[1] - p[0])
        return circle(p[0], radius, normal)
    if tool == "create_circumcircle":
        return circumcircle(p)
    if tool == "create_incircle":
        return incircle(p)
    if tool in {"create_arc", "create_semicircle", "create_sector"}:
        center = (p[0] + p[1]) / 2 if tool == "create_semicircle" else p[0]
        radial = p[0] - center if tool == "create_semicircle" else p[1] - center
        u = unit(radial)
        boundary = circle_path(center, u, perpendicular(u), norm(radial), radians(command.get("sweep", 180)))
        if tool == "create_sector":
            boundary[0] = [p[0].tolist(), *boundary[0], p[0].tolist()]
        return paths(boundary)
    if tool in {"create_ellipse", "create_hyperbola"}:
        obj = {"kind": tool.removeprefix("create_"), "center": p[0].tolist(), "a": command["a"], "b": command["b"]}
        if tool == "create_ellipse":
            obj["rotation"] = command["angle"]
        else:
            obj["orientation"] = command["orientation"]
        return obj
    if tool == "create_parabola":
        foot = projection(p[0], o[0])
        v = unit(p[0] - foot)
        u, vertex = perpendicular(v), (p[0] + foot) / 2
        return paths([[(vertex + t * u + (t*t / (2 * norm(p[0] - foot))) * v).tolist()
                       for t in np.linspace(-command["length"], command["length"], 97)]])
    if tool == "create_plane":
        _, _, n = planar_basis(p)
        return plane(p[0], n)
    if tool == "create_plane_from_normal":
        return plane(vector(command, "origin", dim), vector(command, "normal", dim))
    if tool in {"create_parallel_plane", "create_perpendicular_plane"}:
        origin, n = as_plane(o[0])
        if tool == "create_parallel_plane":
            require(abs((p[0] - origin) @ n) > EPS,
                    "Điểm thuộc mặt phẳng đã cho, không có mặt phẳng song song phân biệt.", "no_unique_solution")
        if tool == "create_perpendicular_plane":
            chosen = unit(vector(command, "normal", dim))
            require(abs(chosen @ n) <= EPS, "Hai pháp tuyến phải vuông góc.")
            n = chosen
        return plane(p[0], n)
    if tool == "intersect_line_plane":
        a, u = as_line(o[0])
        b, n = as_plane(o[1])
        require(abs(u @ n) > EPS * norm(u), "Đường và mặt phẳng không có giao điểm duy nhất.", "no_unique_solution")
        return point(ensure_extent(o[0], a + u * (np.dot(b - a, n) / np.dot(u, n))))
    if tool == "intersect_planes":
        a, n = as_plane(o[0])
        b, m = as_plane(o[1])
        d = np.cross(n, m)
        require(norm(d) > EPS, "Hai mặt phẳng không có giao tuyến duy nhất.", "no_unique_solution")
        origin = np.linalg.solve([n, m, unit(d)], [n @ a, m @ b, 0])
        return line(origin, origin + unit(d))
    if tool in {"create_pyramid", "create_tetrahedron", "create_regular_pyramid"}:
        base = p if tool == "create_regular_pyramid" else p[:-1]
        _, _, n = planar_basis(base)
        if tool == "create_regular_pyramid":
            direction = unit(vector(command, "normal", dim))
            require(abs(direction @ n) >= 1 - EPS, "Hướng trục hình chóp phải vuông góc đáy.")
            center = np.mean(base, axis=0)
            radii = [norm(v - center) for v in base]
            sides = [norm(b - a) for a, b in zip(base, base[1:] + base[:1])]
            require(max(radii) - min(radii) <= EPS and max(sides) - min(sides) <= EPS,
                    "Đáy của chóp đều phải là đa giác đều.")
            apex = center + direction * command["height"]
        else:
            apex = p[-1]
        return polyhedron("pyramid", base, [apex], (apex - base[0]) @ n)
    if tool == "create_cube" and len(p) == 1:
        require("length" in command, "Cần cạnh khi dựng lập phương từ một điểm neo.", "invalid_input")
        length = command["length"]
        normal = unit(vector(command, "normal", dim))
        # Project the least aligned coordinate axis into the base plane.
        axis = np.eye(3)[int(np.argmin(np.abs(normal)))]
        u = unit(axis - (axis @ normal) * normal) * length
        v = np.cross(normal, u)
        a = p[0]
        base = [a, a + u, a + u + v, a + v]
        return polyhedron("cube", base, [q + length * normal for q in base], length)
    if tool == "create_cube":
        require(len(p) >= 3 and "length" not in command,
                "Chọn một điểm neo kèm độ dài cạnh hoặc ba đến bốn đỉnh đáy đã có.", "invalid_input")
    if tool in {"create_prism", "create_cube", "create_cuboid"}:
        base = p
        if tool == "create_prism":
            offset = vector(command, "direction", dim)
        else:
            a, b, d = p[:3]
            u, v = unit(b - a), unit(d - a)
            n = unit(vector(command, "normal", dim))
            require(abs(u @ v) <= EPS and abs(u @ n) <= EPS and abs(v @ n) <= EPS,
                    "Hai cạnh đáy và hướng chiều cao phải đôi một vuông góc.")
            length = norm(b - a)
            if tool == "create_cube":
                require(abs(length - norm(d - a)) <= EPS, "Hai cạnh đáy của lập phương phải bằng nhau.")
            opposite = b + d - a
            if len(p) == 4:
                require(norm(opposite - p[3]) <= EPS, "Điểm thứ tư phải là đỉnh đối diện góc đáy.")
                opposite = p[3]
            base = [a, b, opposite, d]
            offset = n * command.get("height", length)
        _, _, n = planar_basis(base)
        return polyhedron("cube" if tool == "create_cube" else "prism", base,
                          [q + offset for q in base], offset @ n)
    if tool in {"create_cone", "create_cylinder"}:
        a, b = p
        height = norm(b - a)
        unit(b - a)
        geometry = {"coordinates": {"center": a.tolist(), "apex": b.tolist()}} if tool == "create_cone" else {
            "base_center": a.tolist(), "top_center": b.tolist()}
        return {"kind": tool.removeprefix("create_"), "radius": command["radius"], "height": height, **geometry}
    if tool == "create_sphere":
        return {"kind": "sphere", "center": p[0].tolist(), "radius": command["radius"]}
    if tool == "create_section":
        return solid_section(*o)
    if tool in {"create_cube_net", "create_cuboid_net"}:
        length = command["length"]
        width, height = command.get("width", length), command.get("height", length)
        rectangles = [(0, width, length, height), (length, width, width, height),
                      (length + width, width, length, height), (2 * length + width, width, width, height),
                      (0, 0, length, width), (0, width + height, length, width)]
        return paths([[[x + i*w, y + j*h] for i, j in [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]]
                      for x, y, w, h in rectangles])
    if tool.startswith("measure_"):
        return measure(tool, p, o)
    if tool in TRANSFORMATIONS:
        return transform(tool, command, p, o, dim)
    if tool == "transform_object":
        return transform_object(command, p, o[0], dim)
    if tool in GRAPH_TOOLS:
        return graph(tool, command, o)
    if tool in {"mark_angle", "mark_right_angle"}:
        degrees = angle(p[0] - p[1], p[2] - p[1])
        right = abs(degrees - 90) <= EPS
        if tool == "mark_right_angle":
            require(right, "Góc được chọn không vuông.")
        else:
            require(EPS < degrees < 180 - EPS, "Cần góc nằm giữa 0 và 180 độ.")
        return {"kind": "angle", "angle_degrees": degrees, "right_angle": right}
    if tool == "mark_equal_segments":
        first, second = norm(p[1] - p[0]), norm(p[3] - p[2])
        require(min(first, second) > EPS and abs(first - second) <= EPS, "Hai đoạn phải có cùng độ dài dương.")
        return {"kind": "equal_segments", "segments": [[q.tolist() for q in p[:2]], [q.tolist() for q in p[2:]]]}
    if tool == "highlight_object":
        return {"color": "#ea580c", "highlighted": True, "style": {**(o[0].get("style") or {}), "color": "#ea580c"}}
    if tool == "set_visibility":
        return {"hidden": not command["visible"]}
    raise GeometryCommandError("unknown_tool", "Công cụ hình học chưa được hỗ trợ.")


NAMED_POLYGONS = {
    "create_right_triangle", "create_isosceles_triangle", "create_equilateral_triangle",
    "create_rectangle", "create_square", "create_parallelogram", "create_rhombus",
    "create_trapezoid", "create_regular_polygon",
}
TRANSFORMATIONS = {"translate", "reflect_line", "reflect_center", "rotate", "dilate", "reflect_plane"}
GRAPH_TOOLS = {"create_function_graph", "create_graph_tangent", "create_graph_asymptotes",
               "create_graph_intersection", "create_integral_region"}


def transform(tool, command, p, o, dim):
    a = p[0]
    if tool == "translate":
        return point(a + vector(command, "direction", dim))
    if tool in {"reflect_line", "reflect_plane"}:
        return point(2 * projection(a, o[0]) - a)
    center = p[1]
    if tool == "reflect_center":
        return point(2 * center - a)
    if tool == "dilate":
        require(abs(command["factor"]) > EPS, "Tỉ số vị tự phải khác 0.")
        return point(center + command["factor"] * (a - center))
    v = a - center
    theta = radians(command["angle"])
    if dim == 2:
        return point(center + cos(theta) * v + sin(theta) * perpendicular(v))
    if "normal" not in command:
        reject_no_solution("Cần hướng trục quay trong 3D.")
    axis = unit(vector(command, "normal", dim))
    return point(center + cos(theta) * v + sin(theta) * np.cross(axis, v)
                 + axis * (axis @ v) * (1 - cos(theta)))


def transform_object(command, points, obj, dim):
    mode = command["mode"]
    fields = {"translate": "direction", "reflect_line": "direction", "reflect_plane": "normal",
              "rotate": "angle", "dilate": "factor"}
    param = fields.get(mode)
    if param and param not in command:
        raise GeometryCommandError("invalid_input", f"Phép biến đổi cần trường {param}.")
    if mode != "translate":
        require(len(points) == 1, "Cần một điểm tâm hoặc một điểm neo.", "invalid_input")
    reference = []
    if mode == "reflect_line":
        axis = unit(vector(command, "direction", dim))
        reference = [line(points[0], points[0] + axis)]
    if mode == "reflect_plane":
        require(dim == 3, "Đối xứng qua mặt phẳng cần không gian 3D.", "dimension_mismatch")
        reference = [plane(points[0], vector(command, "normal", dim))]

    def apply(position):
        return np.array(transform(mode, command, [np.array(position), *points], reference, dim)["position"])

    kind = obj["kind"]
    if kind == "polygon":
        return polygon([apply(position) for position in vertices_in_order(obj)])
    if kind == "line":
        a, b = map(apply, obj["points"])
        return line(a, b, obj.get("extent", "segment"), arrow=obj.get("arrow", False))
    center = apply(obj["center"])
    radius = obj["radius"] * abs(command.get("factor", 1) if mode == "dilate" else 1)
    if kind == "sphere":
        return {"kind": kind, "center": center.tolist(), "radius": radius}
    normal = None
    if kind == "space_circle":
        normal = apply(np.array(obj["center"]) + np.array(obj["normal"])) - center
    return circle(center, radius, normal)


def object_distance(first, second):
    if first["kind"] == "plane" and second["kind"] == "plane":
        a, n = as_plane(first)
        b, m = as_plane(second)
        return abs(n @ (a - b)) if norm(np.cross(n, m)) <= EPS else 0
    if first["kind"] == "plane":
        first, second = second, first
    a, u = as_line(first)
    low, high = line_bounds(first)
    if second["kind"] == "plane":
        b, n = as_plane(second)
        offset, speed = n @ (a - b), n @ u
        if abs(speed) <= EPS * norm(u):
            return abs(offset)
        return abs(offset + speed * np.clip(-offset / speed, low, high))
    b, v = as_line(second)
    other_low, other_high = line_bounds(second)
    candidates = [norm(a + t*u - ensure_extent(second, a + t*u, clamp=True))
                  for t in {0, low, high} if np.isfinite(t)]
    candidates.extend(norm(b + t*v - ensure_extent(first, b + t*v, clamp=True))
                      for t in {0, other_low, other_high} if np.isfinite(t))
    solution, _, rank, _ = np.linalg.lstsq(np.column_stack([u, -v]), b - a, rcond=None)
    t, s = solution
    if rank == 2 and low <= t <= high and other_low <= s <= other_high:
        candidates.append(norm(a + t*u - (b + s*v)))
    return min(candidates)


def surface_area(obj):
    kind = obj["kind"]
    if kind == "sphere":
        return 4 * pi * obj["radius"]**2
    if kind in {"cone", "cylinder"}:
        r, h = obj["radius"], obj["height"]
        return pi * r * (r + np.hypot(r, h)) if kind == "cone" else 2 * pi * r * (r + h)
    vertices, base, top = polyhedron_vertices(obj)
    faces = [base]
    if kind == "pyramid":
        faces.extend([a, b, obj["apex_name"]] for a, b in zip(base, base[1:] + base[:1]))
    else:
        faces.append(top)
        sides = list(zip(base, top))
        faces.extend([a, b, d, c] for (a, c), (b, d) in zip(sides, sides[1:] + sides[:1]))
    return sum(polygon_area([vertices[name] for name in face]) for face in faces)


def measure(tool, p, o):
    dimension = "length"
    if tool == "measure_distance":
        value = norm(p[1] - p[0])
    elif tool == "measure_point_distance":
        value = norm(p[0] - projection(p[0], o[0], clamp=True))
    elif tool == "measure_object_distance":
        value = object_distance(*o)
    elif tool == "measure_length":
        require(o[0].get("extent", "segment") == "segment", "Chỉ đoạn và vector có độ dài hữu hạn.")
        value = norm(as_line(o[0])[1])
    elif tool.endswith("_angle"):
        dimension = "deg"
        if tool == "measure_vector_angle":
            value = angle(p[1] - p[0], p[3] - p[2])
        elif tool == "measure_line_angle":
            value = angle(as_line(o[0])[1], as_line(o[1])[1], acute=True)
        elif tool == "measure_plane_angle":
            value = angle(as_plane(o[0])[1], as_plane(o[1])[1], acute=True)
        else:
            value = degrees(asin(np.clip(abs(unit(as_line(o[0])[1]) @ as_plane(o[1])[1]), 0, 1)))
    else:
        obj = o[0]
        kind = obj["kind"]
        radius = obj.get("radius")
        if tool == "measure_volume":
            dimension = "volume"
            if kind == "sphere":
                value = 4 * pi * radius**3 / 3
            elif kind in {"cone", "cylinder"}:
                value = pi * radius**2 * obj["height"] / (3 if kind == "cone" else 1)
            elif "base_area" in obj:
                value = obj["base_area"] * obj["height"] / (3 if kind == "pyramid" else 1)
            else:
                vertices = obj["vertices"]
                labels = obj.get("base_order") or list(vertices)[:4]
                base = [np.array(vertices[key]) for key in labels]
                _, _, n = planar_basis(base)
                top = next(np.array(v) for k, v in vertices.items() if k not in labels)
                value = polygon_area(base) * abs(n @ (top - base[0])) / (3 if kind == "pyramid" else 1)
        elif tool == "measure_area":
            dimension = "area"
            if kind == "polygon":
                value = polygon_area(vertices_in_order(obj))
            elif kind in {"pyramid", "prism", "cube", "cone", "cylinder", "sphere"}:
                value = surface_area(obj)
            else:
                value = pi * (radius**2 if radius is not None else obj["a"] * obj["b"])
        elif kind == "polygon":
            vertices = vertices_in_order(obj)
            value = sum(norm(a - b) for a, b in zip(vertices, vertices[1:] + vertices[:1]))
        elif kind == "ellipse":
            from scipy.special import ellipe
            a, b = sorted([obj["a"], obj["b"]], reverse=True)
            value = 4 * a * ellipe(1 - (b/a)**2)
        else:
            value = 2 * pi * radius
    require(np.isfinite(value), "Số đo nằm ngoài miền số hữu hạn.")
    return {"value": float(value), "unit": dimension}


def vertices_in_order(obj):
    vertices = obj["vertices"]
    if isinstance(vertices, list):
        return [np.array(obj["coordinates"][label], dtype=float) for label in vertices]
    return [np.array(vertices[label], dtype=float) for label in obj.get("vertex_order", list(vertices))]


def graph(tool, command, objects):
    if tool == "create_function_graph":
        return draw_function({"expression": command["expression"], "x_range": command["x_range"]})
    first = objects[0]
    payload = {"expression": first["expression"], "x_range": first["x_range"]}
    if tool == "create_graph_tangent":
        return draw_function({**payload, "tangent_at": command["x"]})
    if tool == "create_graph_asymptotes":
        result = draw_function({**payload, "show_asymptotes": True})
        require(result["guides"], "Không xác định được tiệm cận trong miền hỗ trợ.", "no_unique_solution")
        return result
    second = objects[1]
    if tool == "create_integral_region":
        return draw_area_between({**payload, "other_expression": second["expression"], "x_range": command["x_range"]})
    lo, hi = max(first["x_range"][0], second["x_range"][0]), min(first["x_range"][1], second["x_range"][1])
    require(lo < hi, "Hai đồ thị cần khoảng xác định chung.", "no_unique_solution")
    f, g = (FunctionGraph(obj["expression"], lo, hi) for obj in (first, second))
    difference = f.expr - g.expr
    require(difference != 0 and difference.is_rational_function(X),
            "Cần hai hàm hữu tỉ phân biệt để xác định các giao điểm.", "no_unique_solution")
    roots = sorted(x for x in _roots(difference.cancel().as_numer_denom()[0], lo, hi)
                   if f.value(x) is not None and g.value(x) is not None)
    i = command.get("index", 0)
    require((len(roots) == 1 or "index" in command) and i < len(roots),
            "Không có giao điểm đã chọn hoặc cần chọn chỉ số giao điểm.", "no_unique_solution")
    return point(np.array([roots[i], f.value(roots[i])]))
