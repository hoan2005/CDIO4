"""Geometry Command contract and transactional entry point for Canvas construction."""
from dataclasses import dataclass
from math import atan2, degrees, isfinite
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError, create_model

from math_engine.draw.Common import common_fields
from .geometry_registry import NameManager, new_id, new_point_collision, propagate_coordinates
from .construction_solver import ConstructionSolver
from .dependency_graph import GeometryDependencyGraph
from .mutation_constraints import point_mode, project_constraints
from .geometry_tool_math import (
    EPS, GeometryCommandError, as_line, compute, line_bounds, normal_basis,
)

Dimension = Literal["2d", "3d"]
Ref = Annotated[str, Field(min_length=1, max_length=120)]
Number = Annotated[FiniteFloat, Field(strict=True, ge=-1e9, le=1e9)]
Vector = Annotated[list[Number], Field(min_length=2, max_length=3)]
Range = Annotated[list[Number], Field(min_length=2, max_length=2)]
Positive = Annotated[Number, Field(gt=0)]
COMMAND_LIMIT = 64
ERROR_CODES = [
    "unknown_tool", "invalid_input", "object_not_found", "wrong_object_type",
    "dimension_mismatch", "degenerate_geometry", "no_unique_solution",
    "point_collision", "revision_conflict", "fixed_point", "invalid_dependency", "constraint_violation",
]


class CommandHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: Ref
    key: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$")] | None = None
    dimension: Dimension | None = None
    label: Annotated[str, Field(min_length=1, max_length=80)] | None = None


class GeometryCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: Ref
    expected_revision: int | None = Field(default=None, ge=0)
    commands: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=COMMAND_LIMIT)]


class CommandResult(BaseModel):
    key: str | None = None
    tool: str
    object_id: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    value: float | None = None
    unit: str | None = None


class GeometryCanvasDelta(BaseModel):
    add: list[dict[str, Any]]
    update: list[dict[str, Any]]
    remove: list[str]


class GeometryCommandResponse(BaseModel):
    canvas: GeometryCanvasDelta
    results: list[CommandResult]
    canvas_revision: int
    point_modes: dict[str, str] = Field(default_factory=dict)


@dataclass(frozen=True)
class GeometryTool:
    label: str
    dimensions: tuple[str, ...]
    schema: type[CommandHeader]
    point_range: tuple[int, int]
    objects: tuple[tuple[str, ...], ...]
    output: str
    relation: str | None
    precondition: str

    def describe(self):
        schema = self.schema.model_json_schema()
        return {
            "name": schema["properties"]["tool"]["const"],
            "label": self.label,
            "dimensions": self.dimensions,
            "input_schema": schema,
            "output_schema": CommandResult.model_json_schema(),
            "output_kind": self.output,
            "required_object_types": self.objects,
            "point_range": self.point_range,
            "point_roles": POINT_ROLES.get(schema["properties"]["tool"]["const"], ()),
            "object_roles": OBJECT_ROLES.get(schema["properties"]["tool"]["const"], ()),
            "preconditions": self.precondition,
            "computation": f"geometry_tool_math.compute/{self.output}",
            "dependencies": "ID điểm và ID đối tượng đã phân giải",
            "constraint_generation": self.relation,
            "degenerate_case_handling": "Từ chối khi hình suy biến hoặc thiếu nghiệm duy nhất",
            "validation": "Schema, ID, số chiều, điều kiện hình học và tọa độ hữu hạn",
            "error_codes": ERROR_CODES,
        }


TOOLS: dict[str, GeometryTool] = {}


def register(name, label, output, *, dims=("2d", "3d"), points=0, objects=(),
             relation=None, precondition="Các tham chiếu cùng số chiều.", **fields):
    count = (points, points) if isinstance(points, int) else points
    if count[1]:
        default = ... if count[0] else Field(default_factory=list)
        fields["points"] = (Annotated[list[Ref], Field(min_length=count[0], max_length=count[1])], default)
    if objects:
        fields["objects"] = (Annotated[list[Ref], Field(min_length=len(objects), max_length=len(objects))], ...)
    schema = create_model(
        name, __base__=CommandHeader,
        tool=(Literal[name], ...), **fields,
    )
    TOOLS[name] = GeometryTool(label, dims, schema, count, objects, output, relation, precondition)


LINE = ("line",)
PLANE = ("plane",)
CIRCLE = ("circle", "space_circle")
FUNCTION = ("function",)
SHAPE = ("polygon", "pyramid", "prism", "cube", "cone", "cylinder", "sphere", "circle", "space_circle", "ellipse", "line")
VISUAL = ("point", *SHAPE, "plane", "paths", "function", "area_between", "angle", "equal_segments", "hyperbola", "histogram")
XY = ("2d",)
XYZ = ("3d",)

register("create_point", "Điểm", "point", coordinates=(Vector, ...), fixed=(bool, False))
register("create_midpoint", "Trung điểm", "point", points=2, relation="midpoint")
register("create_centroid", "Trọng tâm tam giác", "point", points=3, relation="centroid")
register("create_intersection", "Giao điểm hai đường qua bốn điểm", "point", points=4, relation="line_intersection",
         precondition="Hai đường phải cắt nhau tại đúng một điểm.")
register("create_line_intersection", "Giao điểm hai đối tượng đường", "point", objects=(LINE, LINE), relation="line_intersection",
         precondition="Hai đường phải cắt nhau trong phạm vi đoạn hoặc tia đã chọn.")
register("intersect_line_circle", "Giao điểm đường và đường tròn", "point", dims=XY,
         objects=(LINE, ("circle",)), index=(Literal[0, 1] | None, None), relation="intersection",
         precondition="Chọn chỉ số theo chiều đường nếu có hai giao điểm.")
register("intersect_circles", "Giao điểm hai đường tròn", "point", dims=XY,
         objects=(("circle",), ("circle",)), index=(Literal[0, 1] | None, None), relation="intersection",
         precondition="Chọn chỉ số nếu có hai giao điểm.")
register("create_point_on_object", "Điểm trên đường, đoạn hoặc tia", "point", objects=(LINE,), t=(Number, ...), relation="point_on_line",
         precondition="Tham số t thuộc phạm vi của đường, đoạn hoặc tia.")
register("create_point_on_circle", "Điểm trên đường tròn", "point", objects=(CIRCLE,), angle=(Number, ...), relation="point_on_circle")
register("create_projection", "Hình chiếu lên đường hoặc mặt phẳng", "point", points=1,
         objects=((*LINE, *PLANE),), relation="projection", show_extension=(bool, False))
for tool, label in (("segment", "Đoạn thẳng"), ("line", "Đường thẳng"), ("ray", "Tia"), ("vector", "Vector")):
    fields = {"auxiliary": (bool, False)} if tool == "segment" else {}
    register(f"create_{tool}", label, "line", points=2, precondition="Hai điểm phân biệt.", **fields)
register("create_segment_with_length", "Đoạn thẳng biết độ dài và hướng", "line", points=1,
         length=(Positive, ...), direction=(Vector, ...), endpoint_label=(Ref | None, None),
         lock_anchor=(bool, False), relation="segment_length")
register("create_parallel_line", "Đường thẳng song song", "line", points=1, objects=(LINE,), relation="parallel_lines")
register("create_perpendicular_line", "Đường thẳng vuông góc", "line", points=1, objects=(LINE,),
         normal=(Vector | None, None), relation="perpendicular_lines",
         precondition="Trong 3D cần pháp tuyến của mặt phẳng chứa hướng của cả hai đường.")
register("create_perpendicular_bisector", "Đường trung trực", "line", dims=XY, points=2, relation="perpendicular_bisector")
register("create_angle_bisector", "Phân giác trong", "line", points=3, relation="angle_bisector")
register("create_tangent", "Tiếp tuyến đường tròn", "line", points=1, objects=(CIRCLE,),
         side=(Literal["first", "second"] | None, None), relation="tangent",
         precondition="Từ điểm ngoài đường tròn cần chọn nhánh first hoặc second.")
register("create_polygon", "Đa giác", "polygon", points=(3, 32))
register("create_triangle", "Tam giác", "polygon", points=3)
for tool, label, count, relation in (
    ("right_triangle", "Tam giác vuông", 3, "right_angle"),
    ("isosceles_triangle", "Tam giác cân", 3, "equal_segments"),
    ("equilateral_triangle", "Tam giác đều", 3, "equal_segments"),
    ("rectangle", "Hình chữ nhật", 4, "rectangle"),
    ("square", "Hình vuông", 4, "square"),
    ("parallelogram", "Hình bình hành", 4, "parallelogram"),
    ("rhombus", "Hình thoi", 4, "rhombus"),
    ("trapezoid", "Hình thang", 4, "parallel_lines"),
    ("regular_polygon", "Đa giác đều", None, "regular_polygon"),
):
    fields = {}
    if tool in {"right_triangle", "isosceles_triangle", "rectangle", "trapezoid"}:
        fields["length"] = (Positive, ...)
    if tool in {"parallelogram", "rhombus", "trapezoid"}:
        fields["angle"] = (Annotated[Number, Field(gt=0, lt=180)], ...)
    if tool == "parallelogram":
        fields["length"] = (Positive, ...)
    if tool == "trapezoid":
        fields["top_length"] = (Positive, ...)
    if tool == "square":
        fields["generated_labels"] = (Annotated[list[Ref], Field(min_length=2, max_length=2)] | None, None)
    if count is None:
        fields["sides"] = (Annotated[int, Field(strict=True, ge=3, le=32)], ...)
    register(f"create_{tool}", label, "polygon", dims=XY, points=2, relation=relation,
             side=(Literal["left", "right"], "left"), **fields)

register("create_circle", "Đường tròn biết tâm và bán kính", "circle", points=1, radius=(Positive, ...),
         normal=(Vector | None, None), relation="circle",
         precondition="Đường tròn 3D cần pháp tuyến của mặt phẳng chứa đường tròn.")
register("create_circle_through_point", "Đường tròn biết tâm và một điểm", "circle", points=2,
         normal=(Vector | None, None), relation="circle",
         precondition="Tâm và điểm phân biệt. Trong 3D cần pháp tuyến vuông góc với bán kính.")
register("create_circumcircle", "Đường tròn qua ba điểm hoặc ngoại tiếp tam giác", "circle", points=3, relation="circumcircle")
register("create_incircle", "Đường tròn nội tiếp tam giác", "circle", dims=XY, points=3, relation="incircle")
for tool, label in (("arc", "Cung tròn"), ("semicircle", "Nửa đường tròn"), ("sector", "Hình quạt")):
    fields = {} if tool == "semicircle" else {"sweep": (Annotated[Number, Field(gt=0, le=360)], ...)}
    register(f"create_{tool}", label, "paths", dims=XY, points=2, **fields)
register("create_ellipse", "Elip", "ellipse", dims=XY, points=1, a=(Positive, ...), b=(Positive, ...), angle=(Number, 0))
register("create_hyperbola", "Hyperbol", "hyperbola", dims=XY, points=1, a=(Positive, ...), b=(Positive, ...),
         orientation=(Literal["horizontal", "vertical"], "horizontal"))
register("create_parabola", "Parabol theo tiêu điểm và đường chuẩn", "paths", dims=XY, points=1, objects=(LINE,), length=(Positive, ...),
         relation="parabola")
register("create_plane", "Mặt phẳng qua ba điểm", "plane", dims=XYZ, points=3, relation="coplanar")
register("create_plane_from_normal", "Mặt phẳng qua tọa độ gốc với pháp tuyến", "plane", dims=XYZ,
         origin=(Vector, ...), normal=(Vector, ...),
         precondition="Tọa độ gốc và pháp tuyến có ba thành phần, pháp tuyến khác vector không.")
register("create_parallel_plane", "Mặt phẳng song song", "plane", dims=XYZ, points=1, objects=(PLANE,), relation="parallel_planes")
register("create_perpendicular_plane", "Mặt phẳng vuông góc", "plane", dims=XYZ, points=1, objects=(PLANE,), normal=(Vector, ...),
         relation="perpendicular_planes", precondition="Cần một pháp tuyến vuông góc với pháp tuyến của mặt phẳng tham chiếu.")
register("intersect_line_plane", "Giao đường và mặt phẳng", "point", dims=XYZ, objects=(LINE, PLANE), relation="line_plane_intersection")
register("intersect_planes", "Giao tuyến hai mặt phẳng", "line", dims=XYZ, objects=(PLANE, PLANE), relation="plane_intersection")
register("create_pyramid", "Hình chóp", "pyramid", dims=XYZ, points=(4, 33))
register("create_regular_pyramid", "Hình chóp đều", "pyramid", dims=XYZ, points=(3, 32),
         height=(Positive, ...), normal=(Vector, ...), relation="regular_pyramid")
register("create_tetrahedron", "Tứ diện", "pyramid", dims=XYZ, points=4)
register("create_prism", "Lăng trụ theo vector tịnh tiến", "prism", dims=XYZ, points=(3, 32), direction=(Vector, ...))
register("create_cuboid", "Hình hộp chữ nhật", "prism", dims=XYZ, points=(3, 4),
         height=(Positive, ...), normal=(Vector, ...), relation="cuboid")
register("create_cube", "Hình lập phương", "cube", dims=XYZ, points=(1, 4), normal=(Vector, ...),
         length=(Positive | None, None),
         generated_labels=(Annotated[list[Ref], Field(min_length=7, max_length=7)] | None, None),
         relation="cube", precondition="Dùng một điểm neo và độ dài cạnh, hoặc ba đến bốn đỉnh đáy.")
register("create_cone", "Hình nón", "cone", dims=XYZ, points=2, radius=(Positive, ...))
register("create_cylinder", "Hình trụ", "cylinder", dims=XYZ, points=2, radius=(Positive, ...))
register("create_sphere", "Mặt cầu", "sphere", dims=XYZ, points=1, radius=(Positive, ...))
register("create_section", "Thiết diện khối đa diện lồi", "polygon", dims=XYZ,
         objects=(("pyramid", "prism", "cube"), PLANE),
         precondition="Khối đa diện lồi. Mặt phẳng phải cắt được một tiết diện có diện tích.")
register("create_cube_net", "Khai triển lập phương", "paths", dims=XY, length=(Positive, ...))
register("create_cuboid_net", "Khai triển hình hộp chữ nhật", "paths", dims=XY,
         length=(Positive, ...), width=(Positive, ...), height=(Positive, ...))

register("measure_length", "Độ dài đoạn hoặc vector", "measurement", objects=(LINE,))
register("measure_distance", "Khoảng cách hai điểm", "measurement", points=2)
register("measure_point_distance", "Khoảng cách điểm đến đường hoặc mặt phẳng", "measurement",
         points=1, objects=((*LINE, *PLANE),))
register("measure_object_distance", "Khoảng cách giữa đường và mặt phẳng", "measurement",
         objects=((*LINE, *PLANE), (*LINE, *PLANE)),
         precondition="Với đoạn hoặc tia, đo khoảng cách trong phạm vi của đối tượng.")
register("measure_vector_angle", "Góc giữa hai vector theo thứ tự đầu mút", "measurement", points=4)
register("measure_line_angle", "Góc giữa hai đường", "measurement", objects=(LINE, LINE))
register("measure_line_plane_angle", "Góc giữa đường và mặt phẳng", "measurement", dims=XYZ, objects=(LINE, PLANE))
register("measure_plane_angle", "Góc giữa hai mặt phẳng", "measurement", dims=XYZ, objects=(PLANE, PLANE))
for metric, label in (("perimeter", "Chu vi"), ("area", "Diện tích"), ("volume", "Thể tích")):
    solids = ("pyramid", "prism", "cube", "cone", "cylinder", "sphere")
    planar = ("polygon", *CIRCLE, "ellipse")
    kinds = {"volume": solids, "area": (*planar, *solids), "perimeter": planar}[metric]
    register(f"measure_{metric}", label, "measurement", dims=XYZ if metric == "volume" else (XY + XYZ),
             objects=(kinds,))

register("translate", "Tịnh tiến điểm", "point", points=1, direction=(Vector, ...), relation="translation")
register("reflect_line", "Đối xứng trục của điểm", "point", points=1, objects=(LINE,), relation="reflection")
register("reflect_center", "Đối xứng tâm của điểm", "point", points=2, relation="reflection")
register("rotate", "Quay điểm", "point", points=2, angle=(Number, ...), normal=(Vector | None, None),
         relation="rotation", precondition="Trong 3D cần hướng trục quay đi qua tâm.")
register("dilate", "Vị tự của điểm", "point", points=2, factor=(Number, ...), relation="dilation")
register("reflect_plane", "Đối xứng điểm qua mặt phẳng", "point", dims=XYZ, points=1, objects=(PLANE,), relation="reflection")
register("transform_object", "Biến đổi đường, đa giác, đường tròn hoặc mặt cầu", "shape",
         points=(0, 1), objects=(("line", "polygon", *CIRCLE, "sphere"),), relation="transformation",
         mode=(Literal["translate", "reflect_line", "reflect_center", "rotate", "dilate", "reflect_plane"], ...),
         direction=(Vector | None, None), normal=(Vector | None, None),
         angle=(Number | None, None), factor=(Number | None, None),
         precondition="Tịnh tiến cần vector hướng. Các phép còn lại cần điểm tâm hoặc điểm neo. "
                      "Đối xứng trục cần hướng trục, đối xứng mặt phẳng cần pháp tuyến, quay 3D cần hướng trục.")

register("create_function_graph", "Đồ thị hàm số", "function", dims=XY, expression=(Annotated[str, Field(min_length=1, max_length=160)], ...),
         x_range=(Range, ...))
register("create_graph_tangent", "Tiếp tuyến đồ thị", "function", dims=XY, objects=(FUNCTION,), x=(Number, ...))
register("create_graph_asymptotes", "Tiệm cận đồ thị", "function", dims=XY, objects=(FUNCTION,))
register("create_graph_intersection", "Giao điểm hai đồ thị hữu tỉ", "point", dims=XY, objects=(FUNCTION, FUNCTION),
         index=(Annotated[int, Field(strict=True, ge=0, le=63)] | None, None),
         precondition="Nếu có nhiều giao điểm trong khoảng chung, cần chọn chỉ số theo hoành độ tăng dần.")
register("create_integral_region", "Miền tích phân giữa hai đồ thị", "area_between", dims=XY, objects=(FUNCTION, FUNCTION), x_range=(Range, ...))
register("mark_angle", "Ký hiệu góc", "angle", points=3)
register("mark_right_angle", "Ký hiệu góc vuông", "angle", points=3, relation="right_angle")
register("mark_equal_segments", "Ký hiệu hai đoạn bằng nhau", "equal_segments", points=4, relation="equal_segments")
register("highlight_object", "Tô nổi bật đối tượng", "update", objects=(VISUAL,))
register("set_visibility", "Ẩn hoặc hiện đối tượng", "update", objects=(VISUAL,), visible=(bool, ...))

POINT_ROLES = {
    "create_segment": ("Đầu mút thứ nhất", "Đầu mút thứ hai"),
    "create_ray": ("Gốc tia", "Điểm xác định hướng tia"),
    "create_vector": ("Điểm đầu", "Điểm cuối"),
    "create_angle_bisector": ("Điểm trên cạnh thứ nhất", "Đỉnh góc", "Điểm trên cạnh thứ hai"),
    "mark_right_angle": ("Điểm trên cạnh thứ nhất", "Đỉnh góc", "Điểm trên cạnh thứ hai"),
    "create_right_triangle": ("Đỉnh góc vuông A", "Đầu mút B của cạnh góc vuông AB"),
    "create_isosceles_triangle": ("Đầu mút thứ nhất của đáy", "Đầu mút thứ hai của đáy"),
    "create_circle": ("Tâm đường tròn",),
    "create_circle_through_point": ("Tâm đường tròn", "Điểm trên đường tròn"),
    "create_arc": ("Tâm đường tròn", "Điểm bắt đầu cung"),
    "create_semicircle": ("Đầu mút thứ nhất của đường kính", "Đầu mút thứ hai của đường kính"),
    "create_sector": ("Tâm hình quạt", "Điểm bắt đầu cung"),
    "create_parabola": ("Tiêu điểm",),
    "create_cube": ("Góc đáy", "Điểm kề thứ nhất", "Điểm kề thứ hai", "Đỉnh đối diện đã có"),
    "create_cuboid": ("Góc đáy", "Điểm kề thứ nhất", "Điểm kề thứ hai", "Đỉnh đối diện đã có"),
    "create_cone": ("Tâm đáy", "Đỉnh hình nón"),
    "create_cylinder": ("Tâm đáy dưới", "Tâm đáy trên"),
    "create_sphere": ("Tâm mặt cầu",),
    "create_projection": ("Điểm cần chiếu",),
    "rotate": ("Điểm cần quay", "Tâm quay"),
    "dilate": ("Điểm cần biến đổi", "Tâm vị tự"),
    "reflect_center": ("Điểm cần đối xứng", "Tâm đối xứng"),
    "transform_object": ("Tâm hoặc điểm neo",),
}
OBJECT_ROLES = {
    "create_parabola": ("Đường chuẩn",),
    "create_projection": ("Đường hoặc mặt phẳng nhận hình chiếu",),
    "intersect_line_plane": ("Đường", "Mặt phẳng"),
    "intersect_line_circle": ("Đường", "Đường tròn"),
    "create_section": ("Khối đa diện", "Mặt phẳng cắt"),
    "measure_line_plane_angle": ("Đường", "Mặt phẳng"),
    "create_integral_region": ("Đồ thị thứ nhất", "Đồ thị thứ hai"),
    "transform_object": ("Hình cần biến đổi",),
}


# State edits share the command runner without entering the planner's tool catalogue.
MUTATION_SCHEMAS = {
    "move_point": create_model("MovePoint", __base__=CommandHeader,
                               points=(Annotated[list[Ref], Field(min_length=1, max_length=1)], ...),
                               coordinates=(Vector, ...)),
    "set_segment_length": create_model("SetSegmentLength", __base__=CommandHeader, target_id=(Ref, ...), length=(Positive, ...)),
    "delete_object": create_model("DeleteObject", __base__=CommandHeader, target_id=(Ref, ...)),
    "rename_object": create_model("RenameObject", __base__=CommandHeader, target_id=(Ref, ...), label=(Ref, ...)),
    "set_object_style": create_model(
        "SetObjectStyle", __base__=CommandHeader, target_id=(Ref, ...),
        color=(Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None, None),
        stroke_width=(Annotated[Number, Field(ge=1, le=8)] | None, None),
        opacity=(Annotated[Number, Field(ge=0, le=1)] | None, None),
        label_visible=(bool | None, None),
    ),
    "undo": CommandHeader,
    "redo": CommandHeader,
}


def validate_commands(raw, *, allow_mutations=False):
    if not isinstance(raw, list) or not 1 <= len(raw) <= COMMAND_LIMIT:
        raise GeometryCommandError("invalid_input", "Cần từ 1 đến 64 lệnh hình học.")
    commands, keys = [], set()
    for index, item in enumerate(raw):
        name = item.get("tool") if isinstance(item, dict) else None
        tool = TOOLS.get(name) if isinstance(name, str) else None
        schema = tool.schema if tool else MUTATION_SCHEMAS.get(name) if allow_mutations and isinstance(name, str) else None
        if schema is None:
            tool_name = f" '{name[:120]}'" if isinstance(name, str) else ""
            raise GeometryCommandError("unknown_tool", f"Công cụ hình học{tool_name} chưa được hỗ trợ.", index)
        try:
            command = schema.model_validate(item).model_dump(exclude_none=True)
        except ValidationError as exc:
            fields = []
            for error in exc.errors(include_url=False, include_input=False):
                field = ".".join(map(str, error["loc"]))
                context = error.get("ctx", {})
                if error["type"] in {"too_short", "too_long"}:
                    bound = "min_length" if error["type"] == "too_short" else "max_length"
                    limit = "ít nhất" if error["type"] == "too_short" else "tối đa"
                    reason = f"cần {limit} {context[bound]} phần tử, nhận {context['actual_length']}"
                elif error["type"] == "missing":
                    reason = "thiếu trường bắt buộc"
                elif error["type"] == "string_type" and error["loc"][0] in {"points", "objects"}:
                    reason = "cần chuỗi ID hoặc @key"
                else:
                    reason = error["msg"]
                fields.append(f"`{field}` ({reason})")
            raise GeometryCommandError(
                "invalid_input", f"Lệnh `{name}` có trường không hợp lệ. " + ", ".join(fields), index,
            ) from exc
        point_refs = command.get("points", [])
        for ref in (*point_refs, *command.get("objects", [])):
            key = ref[1:].split(".", 1)[0] if ref in point_refs else ref[1:]
            if ref.startswith("@") and key not in keys:
                raise GeometryCommandError("object_not_found", f"Tham chiếu {ref} cần kết quả của lệnh trước.", index)
        key = command.get("key")
        if key:
            if key in keys or not tool or tool.output == "measurement":
                raise GeometryCommandError("invalid_input", f"Khóa kết quả {key} bị trùng hoặc không trả đối tượng.", index)
            keys.add(key)
        commands.append(command)
    return commands


def _resolve_point_ref(ref, registry, aliases):
    if not ref.startswith("@"):
        return ref
    key, _, member = ref[1:].partition(".")
    object_id = aliases[key]
    if not member:
        return object_id
    bindings = registry["objects"].get(object_id, {}).get("point_ids", {})
    if member in bindings:
        return bindings[member]
    if member.startswith("vertex") and member[6:].isdigit():
        index = int(member[6:]) - 1
        if 0 <= index < len(bindings):
            return list(bindings.values())[index]
    raise GeometryCommandError("object_not_found", f"Không tìm thấy đỉnh {member} trong kết quả @{key}.")


def _resolve(command, state, aliases):
    tool = TOOLS[command["tool"]]
    registry = state["geometry_registry"]
    point_ids = [_resolve_point_ref(ref, registry, aliases) for ref in command.get("points", [])]
    object_ids = [aliases[ref[1:]] if ref.startswith("@") else ref for ref in command.get("objects", [])]
    points, objects, dimensions = [], [], set()
    for ref in point_ids:
        point = registry["points"].get(ref)
        if point is None:
            code = "wrong_object_type" if ref in state["canvas_objects"] else "object_not_found"
            raise GeometryCommandError(code, f"Không xác định được điểm {ref}.")
        points.append(np.array(point["coordinates"], dtype=float))
        dimensions.add(f"{len(points[-1])}d")
    for ref, kinds in zip(object_ids, tool.objects):
        obj = state["canvas_objects"].get(ref)
        if obj is None:
            raise GeometryCommandError("object_not_found", f"Không tìm thấy đối tượng {ref}.")
        if obj.get("kind") not in kinds:
            raise GeometryCommandError("wrong_object_type", f"Đối tượng {ref} phải thuộc loại {', '.join(kinds)}.")
        objects.append(obj)
        # Cube nets use their own planar coordinates and take an explicit length.
        dimensions.add(obj.get("dimension"))
    dimension = command.get("dimension") or (next(iter(dimensions)) if len(dimensions) == 1 else None)
    if dimension is None:
        dimension = f"{len(command['coordinates'])}d" if "coordinates" in command else tool.dimensions[0]
    if dimension not in tool.dimensions or dimensions - {dimension}:
        raise GeometryCommandError("dimension_mismatch", "Các đối tượng và lệnh phải có cùng số chiều được hỗ trợ.")
    return point_ids, object_ids, points, objects, dimension


def _new_object(command, raw, dimension, state, point_ids, object_ids, points, previous=None):
    registry = state["geometry_registry"]
    names = NameManager()
    occupied = set(registry["point_labels"])
    kind = raw["kind"]
    object_id = previous["id"] if previous else new_id({"point": "pt", "line": "line"}.get(kind, "geo"))
    label = command.get("label")
    if label is not None and not label.strip():
        raise GeometryCommandError("invalid_input", "Ký hiệu đối tượng không được để trống.")
    if kind == "point":
        label = previous["label"] if previous else names.clean(label) if label else names.allocate(occupied)
        if not label:
            raise GeometryCommandError("invalid_input", "Ký hiệu điểm không hợp lệ.")
        fixed = command.get("fixed", False)
        control = {"source": "geometry_command" if command["tool"] == "create_point" else "construction",
                   "fixed": fixed, "editable": command["tool"] == "create_point" and not fixed}
        raw.update(label=label, point_ids={label: object_id}, coordinate_control={label: control})
    geometry = raw.pop("vertex_positions", None)
    if geometry is not None:
        bindings, labels = {}, []
        candidates = list(zip(point_ids, points))
        if command["tool"] == "create_section":
            solid = registry["objects"][object_ids[0]]
            for ref in solid["point_ids"].values():
                if ref in registry["points"]:
                    candidates.append((ref, registry["points"][ref]["coordinates"]))
        old_bindings = list((previous or {}).get("point_ids", {}).items())
        old_owned = set((previous or {}).get("generated_point_ids", []))
        generated = []
        for index, position in enumerate(geometry):
            seed = next((ref for ref, point in candidates if np.array_equal(point, position)), None)
            old_name, old_id = old_bindings[index] if index < len(old_bindings) else (None, None)
            name = registry["points"][seed]["label"] if seed else old_name
            if not name and not seed and command.get("generated_labels"):
                name = names.require_available(command["generated_labels"][len(generated)], occupied | set(labels))
                occupied.add(name)
            if not name or name in bindings:
                name = names.allocate(occupied | set(labels))
                occupied.add(name)
            labels.append(name)
            bindings[name] = seed or (old_id if old_id in old_owned else new_id("pt"))
            if not seed:
                generated.append(bindings[name])
        raw.update(point_ids=bindings, generated_point_ids=generated, vertices=dict(zip(labels, geometry)))
        if kind == "polygon":
            raw["vertex_order"] = labels
            raw["edges"] = [{"start": a, "end": b} for a, b in zip(labels, labels[1:] + labels[:1])]
            if dimension == "2d":
                raw.update(vertices=labels, coordinates=dict(zip(labels, geometry)))
        elif kind == "pyramid":
            raw.update(base_order=labels[:-1], apex_name=labels[-1])
        elif kind in {"prism", "cube"}:
            half = len(labels) // 2
            raw.update(base_order=labels[:half], top_order=labels[half:])
    if kind == "line" and point_ids:
        bindings = {}
        references = {}
        for position in raw["points"]:
            seed = next((ref for ref, point in zip(point_ids, points) if np.array_equal(point, position)), None)
            if seed is None:
                continue
            name = registry["points"][seed]["label"]
            if name in bindings:
                name = names.allocate(occupied | set(bindings))
            bindings[name], references[name] = seed, position
        if command["tool"] == "create_segment_with_length":
            old_ids = (previous or {}).get("generated_point_ids", [])
            endpoint_id = old_ids[0] if old_ids else new_id("pt")
            old_names = (previous or {}).get("point_ids", {})
            endpoint_name = next((name for name, ref in old_names.items() if ref == endpoint_id), None)
            endpoint_name = endpoint_name or command.get("endpoint_label") or names.allocate(occupied | set(bindings))
            if endpoint_name in bindings:
                raise GeometryCommandError("invalid_input", "Hai đầu đoạn cần ký hiệu khác nhau.")
            bindings[endpoint_name] = endpoint_id
            raw["generated_point_ids"] = [endpoint_id]
        if len(bindings) == 2:
            raw.update(point_names=list(bindings), point_ids=bindings)
        elif bindings:
            raw.update(reference_points=references, point_ids=bindings)
        if command.get("auxiliary"):
            raw.update(common_fields({"role": "auxiliary", "style": {"color": "#dc2626", "line_style": "solid"}}))
            raw.update(label="Đường thẳng " + "".join(bindings), group_ids=list(dict.fromkeys(
                group_id for ref in point_ids for group_id in registry["points"][ref]["group_ids"]
            )))
    if kind == "cone":
        raw["point_ids"] = dict(zip(("center", "apex"), point_ids))
    if kind in {"angle", "equal_segments"}:
        labels, bindings = [], {}
        for ref in point_ids:
            name = next((name for name in bindings if bindings[name] == ref), None)
            if name is None:
                name = registry["points"][ref]["label"]
                if name in bindings:
                    name = names.allocate(occupied | set(bindings))
            labels.append(name)
            bindings[name] = ref
        raw.update(coordinates={name: registry["points"][ref]["coordinates"] for name, ref in bindings.items()},
                   point_ids=bindings)
        if kind == "angle":
            raw.update(points=labels, marker_size=.35)
        else:
            raw.update(segments=[{"start": labels[0], "end": labels[1]}, {"start": labels[2], "end": labels[3]}],
                       mark_count=1)
    raw.update(id=object_id, dimension=dimension)
    if label or "label" not in raw:
        raw["label"] = label or TOOLS[command["tool"]].label
    return raw


def _validate_finite(value):
    if isinstance(value, dict):
        for item in value.values():
            _validate_finite(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _validate_finite(item)
    elif isinstance(value, float) and not isfinite(value):
        raise GeometryCommandError("degenerate_geometry", "Kết quả hình học vượt miền số hữu hạn.")


def refresh_command_dependents(manager, conversation_id, before, *, edited_recipe=None):
    """Evaluate only affected recipes in dependency order."""
    state = manager.get_state(conversation_id)
    old_points, new_points = (s["geometry_registry"]["points"] for s in (before, state))
    changed_points = {key for key in new_points.keys() & old_points.keys()
                      if new_points[key]["coordinates"] != old_points[key]["coordinates"]}
    previous_objects = before["canvas_objects"]
    changed_objects = {key for key, obj in state["canvas_objects"].items()
                       if key in previous_objects and obj != previous_objects[key]}
    ordered = GeometryDependencyGraph(state).dirty_order(changed_points | changed_objects)
    updated = {}
    for object_id in ordered:
        obj = state["canvas_objects"].get(object_id, {})
        command = obj.get("geometry_command")
        if not command or not obj["dependencies"]:
            continue
        if object_id in changed_points and object_id != edited_recipe and obj["kind"] == "point":
            raise GeometryCommandError("invalid_input", "Điểm dựng phụ thuộc được cập nhật qua điểm nguồn.")
        if object_id != edited_recipe and not (changed_points | changed_objects).intersection(obj["dependencies"]):
            continue
        point_ids, object_ids, points, objects, dimension = _resolve(command, state, {})
        raw = compute(command, points, objects, int(dimension[0]))
        _validate_finite(raw)
        replacement = _new_object(command, raw, dimension, state, point_ids, object_ids, points, previous=obj)
        replacement["label"] = obj["label"]
        if obj.get("highlighted"):
            replacement["color"] = obj["color"]
        manager.update_object(conversation_id, object_id, replacement)
        state = manager.get_state(conversation_id)
        merged = state["canvas_objects"][object_id]
        updated[object_id] = merged
        changed_objects.add(object_id)
        new_ids = merged.get("generated_point_ids", [object_id] if obj["kind"] == "point" else [])
        changed_points.update(new_ids)
        positions = {key: state["geometry_registry"]["points"][key]["coordinates"] for key in new_ids}
        if not positions:
            continue
        for key, update in propagate_coordinates(
            state["canvas_objects"], state["geometry_registry"], positions, ConstructionSolver(),
        ).items():
            manager.update_object(conversation_id, key, update)
            updated[key] = update
            changed_objects.add(key)
        state = manager.get_state(conversation_id)
        changed_points.update(key for key, point in state["geometry_registry"]["points"].items()
                              if key in old_points and point["coordinates"] != old_points[key]["coordinates"]
                              and key not in new_ids)
    return list(updated.values())


def move_point(manager, conversation_id, state, point_id, position):
    registry = state["geometry_registry"]
    if point_id not in registry["points"]:
        raise GeometryCommandError("object_not_found", f"Không tìm thấy điểm {point_id}.")
    if len(position) != len(registry["points"][point_id]["coordinates"]):
        raise GeometryCommandError("dimension_mismatch", "Tọa độ mới phải giữ nguyên số chiều.")
    GeometryDependencyGraph(state).dirty_order({point_id})
    mode = point_mode(state, point_id)
    if mode in {"fixed", "derived"}:
        raise GeometryCommandError("fixed_point", "Điểm cố định hoặc điểm dựng chỉ di chuyển theo điểm nguồn.")

    if mode == "constrained":
        for owner in registry["points"][point_id]["object_ids"]:
            obj = state["canvas_objects"][owner]
            generated = obj.get("generated_point_ids", [])
            if point_id not in generated:
                continue
            recipe = obj.get("geometry_command", {})
            if recipe.get("tool") == "create_cube" and len(recipe["points"]) == 1:
                anchor = recipe["points"][0]
                points = registry["points"]
                delta = np.array(position) - points[point_id]["coordinates"]
                target = np.array(points[anchor]["coordinates"]) + delta
                move_point(manager, conversation_id, state, anchor, target.tolist())
                return
            if recipe.get("tool") == "create_square":
                corner = generated.index(point_id)
                anchor, moving = recipe["points"] if corner == 0 else reversed(recipe["points"])
                side = 1 if recipe["side"] == "left" else -1
                sign = (2 * corner - 1) * side
                if point_mode(state, moving) == "fixed" and point_mode(state, anchor) != "fixed":
                    origin = np.array(registry["points"][moving]["coordinates"])
                    x, y = np.array(position) - origin
                    target = origin - sign * np.array([-y, x])
                    moving = anchor
                else:
                    # Invert the square formula while retaining the opposite vertex.
                    origin = np.array(registry["points"][anchor]["coordinates"])
                    delta = np.array(position) - origin
                    target = origin + (delta + sign * np.array([-delta[1], delta[0]])) / 2
                move_point(manager, conversation_id, state, moving, target.tolist())
                return
            if recipe.get("tool") != "create_segment_with_length":
                continue
            start = registry["points"][recipe["points"][0]]["coordinates"]
            direction = np.array(position) - start
            if np.linalg.norm(direction) <= EPS:
                raise GeometryCommandError("degenerate_geometry", "Hướng kéo phải khác điểm neo của đoạn.")
            manager.update_object(conversation_id, owner, {"geometry_command": {**recipe, "direction": direction.tolist()}})
            refresh_command_dependents(manager, conversation_id, state, edited_recipe=owner)
            return

    if mode == "on_object":
        recipe = dict(state["canvas_objects"][point_id]["geometry_command"])
        support = state["canvas_objects"][recipe["objects"][0]]
        target = np.array(position)
        if recipe["tool"] == "create_point_on_object":
            start, direction = as_line(support)
            recipe["t"] = float(np.clip((target - start) @ direction / (direction @ direction), *line_bounds(support)))
        else:
            offset = target - support["center"]
            if len(position) == 3:
                normal = np.array(support["normal"])
                u = normal_basis(normal)
                v = np.cross(normal, u)
                x, y = offset @ u, offset @ v
            else:
                x, y = offset
            if abs(x) + abs(y) <= EPS:
                raise GeometryCommandError("degenerate_geometry", "Không xác định được hướng từ tâm đường tròn.")
            recipe["angle"] = degrees(atan2(y, x))
        manager.update_object(conversation_id, point_id, {"geometry_command": recipe})
        refresh_command_dependents(manager, conversation_id, state, edited_recipe=point_id)
        return

    projected = project_constraints(state, point_id, position) if mode == "constrained" else position
    coords = registry["points"]
    delta = np.array(projected) - coords[point_id]["coordinates"]
    moved = {point_id: projected}
    pending = [point_id]
    seen_cubes = set()
    while pending:
        for key in coords[pending.pop()]["object_ids"]:
            obj = state["canvas_objects"][key]
            if key in seen_cubes or obj["kind"] != "cube" or obj.get("geometry_command"):
                continue
            seen_cubes.add(key)
            for ref in registry["objects"][key]["point_ids"].values():
                if ref not in moved:
                    moved[ref] = (np.array(coords[ref]["coordinates"]) + delta).tolist()
                    pending.append(ref)
    _write_point_positions(manager, conversation_id, state, moved)


def _write_point_positions(manager, conversation_id, state, positions):
    for key, update in propagate_coordinates(
        state["canvas_objects"], state["geometry_registry"], positions, ConstructionSolver(),
    ).items():
        manager.update_object(conversation_id, key, update)
    refresh_command_dependents(manager, conversation_id, state)


def _set_segment_length(manager, conversation_id, state, object_id, length):
    obj = state["canvas_objects"].get(object_id)
    if obj is None:
        raise GeometryCommandError("object_not_found", f"Không tìm thấy đoạn {object_id}.")
    registry = state["geometry_registry"]
    bindings = registry["objects"][object_id]["point_ids"]
    names = obj.get("point_names", list(bindings))
    if obj.get("kind") not in {"line", "segment"} or obj.get("extent", "segment") != "segment" or len(names) != 2:
        raise GeometryCommandError("wrong_object_type", "Cần một đoạn thẳng có hai đầu mút.")
    endpoints = [bindings.get(name) for name in names]
    if len(set(endpoints)) != 2 or not all(ref in registry["points"] for ref in endpoints):
        raise GeometryCommandError("invalid_dependency", "Thiếu ID của hai đầu mút đoạn thẳng.")
    recipe = obj.get("geometry_command", {})
    if recipe.get("tool") == "create_segment_with_length":
        relations = [{**item, "parameters": {**item["parameters"], "length": length}}
                     for item in obj.get("construction_constraints", [])]
        manager.update_object(conversation_id, object_id, {
            "geometry_command": {**recipe, "length": length}, "construction_constraints": relations,
        })
        refresh_command_dependents(manager, conversation_id, state, edited_recipe=object_id)
        return

    coordinates = registry["points"]
    for anchor, moving in (endpoints, endpoints[::-1]):
        if point_mode(state, moving) in {"fixed", "derived", "on_object"}:
            continue
        if any(moving in state["canvas_objects"][owner].get("generated_point_ids", ())
               for owner in coordinates[moving]["object_ids"]):
            continue
        origin = np.array(coordinates[anchor]["coordinates"])
        direction = np.array(coordinates[moving]["coordinates"]) - origin
        norm = np.linalg.norm(direction)
        if norm <= EPS:
            raise GeometryCommandError("degenerate_geometry", "Hai đầu mút đang trùng nhau nên không xác định được hướng.")
        _write_point_positions(manager, conversation_id, state, {moving: (origin + direction * length / norm).tolist()})
        manager.set_constraint(conversation_id, f"segment_length:{object_id}", {
            "type": "segment_length", "segment": endpoints, "length": length,
            "object_ids": [object_id], "enforcement": "hard", "source": "geometry_mutation",
        })
        return
    raise GeometryCommandError("fixed_point", "Cần ít nhất một đầu mút có thể di chuyển để sửa độ dài.")


def apply_mutation(manager, conversation_id, command, state, aliases):
    tool = command["tool"]
    if tool == "move_point":
        ref = command["points"][0]
        key = _resolve_point_ref(ref, state["geometry_registry"], aliases)
        position = command["coordinates"]
        if command.get("dimension", f"{len(position)}d") != f"{len(position)}d":
            raise GeometryCommandError("dimension_mismatch", "Số chiều không khớp với tọa độ.")
        move_point(manager, conversation_id, state, key, position)
    else:
        key = command["target_id"]
        if tool == "rename_object":
            manager.rename_geometry(conversation_id, key, command["label"])
        elif tool == "set_object_style":
            style = {name: command[name] for name in ("color", "stroke_width", "opacity", "label_visible")
                     if name in command}
            if style:
                manager.set_display_style(conversation_id, key, style)
        elif tool == "set_segment_length":
            _set_segment_length(manager, conversation_id, state, key, command["length"])
        else:
            manager.delete_geometry(conversation_id, key)
    return CommandResult(tool=tool, object_id=key).model_dump(exclude_none=True)


def run_geometry_commands(manager, conversation_id, raw_commands, expected_revision=None, *, preview=False):
    commands = validate_commands(raw_commands, allow_mutations=True)
    if preview and any(command["tool"] not in TOOLS for command in commands):
        raise GeometryCommandError("invalid_input", "Lệnh chỉnh sửa không dùng trong bản xem trước.")
    history = next((cmd["tool"] for cmd in commands if cmd["tool"] in {"undo", "redo"}), None)
    if history and len(commands) != 1:
        raise GeometryCommandError("invalid_input", "Hoàn tác và làm lại phải gửi riêng.")
    aliases, results = {}, []
    try:
        with manager.canvas_transaction(conversation_id, expected_revision, history=history, preview=preview) as commit:
            before = manager.get_state(conversation_id)
            if history:
                manager.restore_canvas_history(conversation_id, history)
                results.append({"tool": history})
            for index, command in enumerate([] if history else commands):
                state = manager.get_state(conversation_id)
                try:
                    if command["tool"] in MUTATION_SCHEMAS:
                        results.append(apply_mutation(manager, conversation_id, command, state, aliases))
                        continue
                    point_ids, object_ids, points, objects, dimension = _resolve(command, state, aliases)
                    tool = TOOLS[command["tool"]]
                    raw = compute(command, points, objects, int(dimension[0]))
                    _validate_finite(raw)
                    dependencies = list(dict.fromkeys([*point_ids, *object_ids]))
                    result = CommandResult(key=command.get("key"), tool=command["tool"], dependencies=dependencies)
                    if tool.output == "measurement":
                        result.value, result.unit = raw["value"], raw["unit"]
                    elif tool.output == "update":
                        result.object_id = object_ids[0]
                        manager.update_object(conversation_id, result.object_id, raw)
                    else:
                        obj = _new_object(command, raw, dimension, state, point_ids, object_ids, points)
                        result.object_id = obj["id"]
                        obj["dependencies"] = dependencies
                        obj["geometry_command"] = {**command, "dimension": dimension,
                                                   **({"points": point_ids} if point_ids else {}),
                                                   **({"objects": object_ids} if object_ids else {})}
                        if tool.relation:
                            result.constraints = [{"type": tool.relation, "point_ids": point_ids,
                                                   "result_point_ids": list(obj.get("point_ids", {}).values()),
                                                   "object_ids": [*object_ids, obj["id"]],
                                                   "parameters": {key: value for key, value in command.items()
                                                                  if key not in CommandHeader.model_fields
                                                                  and key not in {"points", "objects"}},
                                                   "method": "construction_formula"}]
                            if command["tool"] == "create_right_triangle":
                                first, second, third = obj["point_ids"].values()
                                result.constraints[0]["angle_points"] = [second, first, third]
                                result.constraints[0]["angle_degrees"] = 90
                            elif command["tool"] == "mark_right_angle":
                                result.constraints[0]["angle_points"] = point_ids
                                result.constraints[0]["angle_degrees"] = 90
                            obj["construction_constraints"] = result.constraints
                        manager.add_object(conversation_id, obj)
                        after = manager.get_state(conversation_id)
                        collision = new_point_collision(state["geometry_registry"]["points"],
                                                        after["geometry_registry"]["points"])
                        if collision:
                            a, b = collision
                            raise GeometryCommandError("point_collision", f"Hai điểm {a} và {b} trùng tọa độ.")
                    if result.key:
                        aliases[result.key] = result.object_id
                    results.append(result.model_dump(exclude_none=True))
                except GeometryCommandError as exc:
                    exc.index = index
                    raise
                except KeyError as exc:
                    raise GeometryCommandError("object_not_found", f"Không tìm thấy đối tượng {exc}.", index) from exc
                except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
                    raise GeometryCommandError("degenerate_geometry", str(exc), index) from exc
            after = manager.get_state(conversation_id)
            if not history:
                collision = new_point_collision(before["geometry_registry"]["points"], after["geometry_registry"]["points"])
                if collision:
                    a, b = collision
                    raise GeometryCommandError("point_collision", f"Hai điểm {a} và {b} trùng tọa độ.")
            old, new = before["canvas_objects"], after["canvas_objects"]
            commit()
            response = {
                "canvas": {
                    "add": [item for key, item in new.items() if key not in old],
                    "update": [
                        {**({"display_style": {}} if "display_style" in old[key] else {}),
                         **({"hidden": False} if "hidden" in old[key] else {}), **item}
                        for key, item in new.items() if key in old and item != old[key]
                    ],
                    "remove": [key for key in old if key not in new],
                },
                "results": results, **manager.canvas_metadata(conversation_id),
            }
            if preview:
                response["canvas_revision"] = before["canvas_revision"]
            return response
    except ValueError as exc:
        # Local import avoids a StateManager/geometry package dependency cycle.
        from state.state_manager import CanvasRevisionError
        if isinstance(exc, CanvasRevisionError):
            raise GeometryCommandError("revision_conflict", str(exc)) from exc
        raise
