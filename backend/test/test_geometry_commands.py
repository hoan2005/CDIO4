import unittest

from geometry_validator.geometry_commands import GeometryCommandError, run_geometry_commands
from state.state_manager import StateManager


class GeometryCommandsTests(unittest.TestCase):
    def setUp(self):
        self.state = StateManager()

    def run_commands(self, *commands):
        return run_geometry_commands(self.state, "construction", list(commands))

    def test_chat_plans_projection_then_adjustable_square_pyramid(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        def draw(message):
            with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
                xuly_chatbot, "llm_client", object(),
            ):
                return xuly_chatbot.xuly_thongtin(message, "construction")

        result = draw(
            "Vẽ mặt phẳng (P): z=0. Lấy M(2,3,5), dựng hình chiếu vuông góc H của M lên (P) và đoạn MH.",
        )
        projection = {obj["label"]: obj for obj in result["canvas"]["add"]}
        self.assertEqual(projection["(P)"]["origin"][2], 0)
        self.assertEqual(projection["H"]["position"], [2, 3, 0])
        self.assertEqual(projection["MH"]["points"], [[2, 3, 5], [2, 3, 0]])

        result = draw(
            "Vẽ hình chóp S.ABCD có đáy ABCD là hình vuông cạnh 4. Gọi O là tâm đáy. "
            "Đỉnh S nằm trên đường thẳng qua O vuông góc với đáy, có chiều cao ban đầu SO=5. "
            "Cho phép thay đổi chiều cao SO. Vẽ các cạnh và đường cao SO.",
        )
        objects = result["canvas"]["add"]
        solid = next(obj for obj in objects if obj["kind"] == "pyramid")
        apex = next(obj for obj in objects if obj["label"] == "S")
        center = next(obj for obj in objects if obj["label"] == "O")
        height = next(obj for obj in objects if obj["label"] == "SO")
        self.assertEqual(solid["base_order"], list("ABCD"))
        base = [solid["vertices"][label] for label in solid["base_order"]]
        self.assertEqual([[p[0] - base[0][0], p[1], p[2]] for p in base],
                         [[0, 0, 0], [4, 0, 0], [4, 4, 0], [0, 4, 0]])
        x, y, _ = center["position"]
        self.assertEqual([x, y, 0], [base[0][0] + 2, 2, 0])
        self.assertEqual(height["points"], [[x, y, 5], [x, y, 0]])
        self.assertEqual(result["point_modes"][apex["id"]], "on_object")

        delta = self.run_commands(dict(tool="move_point", points=[apex["id"]], coordinates=[x + 3, y - 2, 7]))
        updated = {obj["id"]: obj for obj in delta["canvas"]["update"]}
        self.assertEqual(updated[apex["id"]]["position"], [x, y, 7])
        self.assertEqual(updated[solid["id"]]["vertices"]["S"], [x, y, 7])
        self.assertEqual(updated[height["id"]]["points"], [[x, y, 7], [x, y, 0]])

    def test_chat_projection_with_a_free_point_updates_when_dragged(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot, "llm_client", object(),
        ):
            result = xuly_chatbot.xuly_thongtin(
                "Trong không gian Oxyz, vẽ mặt phẳng (P): z=0. Lấy điểm tự do M(2,3,5). "
                "Dựng hình chiếu vuông góc H của M lên (P) và đoạn thẳng MH.",
                "construction",
            )
        objects = {obj["label"]: obj for obj in result["canvas"]["add"]}
        self.assertEqual(set(objects), {"(P)", "M", "H", "MH"})
        self.assertEqual(objects["(P)"]["normal"], [0, 0, 1])
        self.assertEqual(objects["H"]["position"], [2, 3, 0])
        source, foot = objects["M"]["id"], objects["H"]["id"]
        self.assertEqual(result["point_modes"][source], "free")
        self.assertEqual(result["point_modes"][foot], "derived")
        for position in ([0, 1, 7], [-4, 6, -3]):
            delta = self.run_commands(dict(tool="move_point", points=[source], coordinates=position))
            updated = {obj["id"]: obj for obj in delta["canvas"]["update"]}
            projected = position[:2] + [0]
            self.assertEqual(updated[foot]["position"], projected)
            self.assertEqual(updated[objects["MH"]["id"]]["points"], [position, projected])
            self.assertNotIn(objects["(P)"]["id"], updated)

    def test_right_triangle_is_constructed_from_references(self):
        result = self.run_commands(
            dict(tool="create_point", key="a", coordinates=[0, 0]),
            dict(tool="create_point", key="b", coordinates=[4, 0]),
            dict(tool="create_right_triangle", points=["@a", "@b"], length=3),
        )
        a, b, triangle = result["canvas"]["add"]
        self.assertEqual(list(triangle["coordinates"].values()), [[0, 0], [4, 0], [0, 3]])
        self.assertEqual(triangle["dependencies"], [a["id"], b["id"]])
        self.assertEqual(result["results"][-1]["constraints"][0]["type"], "right_angle")
        self.assertEqual(result["results"][-1]["constraints"][0]["angle_points"],
                         [b["id"], a["id"], list(triangle["point_ids"].values())[-1]])

    def test_failing_plan_rolls_back_earlier_commands(self):
        with self.assertRaises(GeometryCommandError) as caught:
            self.run_commands(
                dict(tool="create_point", key="a", coordinates=[0, 0]),
                dict(tool="create_segment", points=["@a", "missing"]),
            )
        self.assertEqual(caught.exception.code, "object_not_found")
        self.assertEqual(self.state.get_state("construction")["canvas_objects"], {})

    def test_parallel_lines_have_no_unique_intersection(self):
        commands = [dict(tool="create_point", key=key, coordinates=xy)
                    for key, xy in zip("abcd", [[0, 0], [1, 0], [0, 1], [1, 1]])]
        with self.assertRaises(GeometryCommandError) as caught:
            self.run_commands(*commands, dict(tool="create_intersection", points=["@a", "@b", "@c", "@d"]))
        self.assertEqual(caught.exception.code, "no_unique_solution")
    def test_registry_tools_run_without_models_and_check_references(self):
        from math import pi
        from geometry_validator.geometry_commands import TOOLS

        points = {
            "a": [0, 0], "b": [4, 0], "c": [0, 3], "d": [4, 3],
            "e": [-2, -3], "f": [6, 5], "h": [6, 0], "i": [0, -5], "j": [0, 7], "k": [2, 5],
            "a3": [0, 0, 0], "b3": [4, 0, 0], "c3": [4, 4, 0], "d3": [0, 4, 0],
            "e3": [1, 1, 5], "p3": [2, 3, 5], "z3": [0, 0, 6],
            "l3": [2, 1, -2], "m3": [2, 1, 3], "n3": [-4, -4, 2],
            "o3": [-2, -4, 2], "q3": [-4, -2, 2],
        }

        def cmd(name, p="", o="", **data):
            return {"tool": name, **({"points": ["@" + ref for ref in p.split()]} if p else {}),
                    **({"objects": ["@" + ref for ref in o.split()]} if o else {}), **data}

        setup = [dict(tool="create_point", key=key, coordinates=coordinates) for key, coordinates in points.items()]
        setup += [
            cmd("create_line", "a b", key="horizontal"),
            cmd("create_line", "e f", key="slanted"),
            cmd("create_line", "i j", key="vertical"),
            cmd("create_segment", "b d", key="segment"),
            cmd("create_line", "l3 m3", key="through"),
            cmd("create_circle", "a", radius=2, key="circle"),
            cmd("create_circle", "b", radius=3, key="circle2"),
            cmd("create_plane", "a3 b3 d3", key="xy"),
            cmd("create_plane", "a3 d3 z3", key="yz"),
            cmd("create_plane", "n3 o3 q3", key="slice"),
            cmd("create_triangle", "a b c", key="triangle"),
            cmd("create_sphere", "e3", radius=2, key="sphere"),
            cmd("create_function_graph", expression="x", x_range=[-3, 3], key="f1"),
            cmd("create_function_graph", expression="2-x", x_range=[-3, 3], key="f2"),
            cmd("create_function_graph", expression="1/x", x_range=[-3, 3], key="reciprocal"),
        ]
        cases = [
            (cmd("create_point", coordinates=[11, 17]), "point", [11, 17]),
            (cmd("create_midpoint", "a b"), "point", [2, 0]),
            (cmd("create_centroid", "a b c"), "point", [4/3, 1]),
            (cmd("create_intersection", "a b e f"), "point", [1, 0]),
            (cmd("create_line_intersection", o="slanted vertical"), "point", [0, -1]),
            (cmd("intersect_line_circle", o="horizontal circle", index=1), "point", [2, 0]),
            (cmd("intersect_circles", o="circle circle2", index=0), "point", None),
            (cmd("create_point_on_object", o="horizontal", t=.25), "point", [1, 0]),
            (cmd("create_point_on_circle", o="circle", angle=90), "point", [0, 2]),
            (cmd("create_projection", "k", "horizontal"), "point", [2, 0]),
            (cmd("create_segment", "a b"), "line", None),
            (cmd("create_line", "a b"), "line", None),
            (cmd("create_ray", "a b"), "line", None),
            (cmd("create_vector", "a3 e3"), "line", None),
            (cmd("create_segment_with_length", "a", length=5, direction=[2, 0]), "line", None),
            (cmd("create_parallel_line", "c", "horizontal"), "line", None),
            (cmd("create_perpendicular_line", "b", "horizontal"), "line", None),
            (cmd("create_perpendicular_bisector", "a b"), "line", None),
            (cmd("create_angle_bisector", "b a c"), "line", None),
            (cmd("create_tangent", "b", "circle", side="first"), "line", None),
            (cmd("create_polygon", "a b d c"), "polygon", None),
            (cmd("create_triangle", "a b c"), "polygon", None),
            (cmd("create_right_triangle", "a b", length=2), "polygon", None),
            (cmd("create_isosceles_triangle", "a b", length=2), "polygon", None),
            (cmd("create_equilateral_triangle", "a b"), "polygon", None),
            (cmd("create_regular_polygon", "a b", sides=5), "polygon", None),
            (cmd("create_rectangle", "a b", length=2), "polygon", None),
            (cmd("create_square", "a b"), "polygon", None),
            (cmd("create_parallelogram", "a b", angle=50, length=3), "polygon", None),
            (cmd("create_rhombus", "a b", angle=52), "polygon", None),
            (cmd("create_trapezoid", "a b", angle=60, length=2, top_length=3), "polygon", None),
            (cmd("create_circle", "a3", radius=2, normal=[0, 1, 0]), "space_circle", None),
            (cmd("create_circle_through_point", "a b"), "circle", None),
            (cmd("create_circumcircle", "a b c"), "circle", None),
            (cmd("create_incircle", "a b c"), "circle", None),
            (cmd("create_arc", "a b", sweep=360), "paths", None),
            (cmd("create_semicircle", "a b"), "paths", None),
            (cmd("create_sector", "a b", sweep=45), "paths", None),
            (cmd("create_ellipse", "a", a=3, b=2, angle=30), "ellipse", None),
            (cmd("create_hyperbola", "a", a=3, b=2, orientation="vertical"), "hyperbola", None),
            (cmd("create_parabola", "c", "horizontal", length=3), "paths", None),
            (cmd("create_plane", "a3 b3 d3"), "plane", None),
            (cmd("create_plane_from_normal", origin=[1, 2, 3], normal=[0, 2, 0]), "plane", None),
            (cmd("create_parallel_plane", "z3", "xy"), "plane", None),
            (cmd("create_perpendicular_plane", "z3", "xy", normal=[1, 0, 0]), "plane", None),
            (cmd("intersect_line_plane", o="through xy"), "point", [2, 1, 0]),
            (cmd("intersect_planes", o="xy yz"), "line", None),
            (cmd("create_pyramid", "a3 b3 c3 d3 e3"), "pyramid", None),
            (cmd("create_regular_pyramid", "a3 b3 c3 d3", normal=[0, 0, 1], height=4), "pyramid", None),
            (cmd("create_tetrahedron", "a3 b3 d3 e3"), "pyramid", None),
            (cmd("create_prism", "a3 b3 c3 d3", direction=[1, 0, 3]), "prism", None),
            (cmd("create_cuboid", "a3 b3 d3 c3", normal=[0, 0, 1], height=3), "prism", None),
            (cmd("create_cube", "a3 b3 d3 c3", normal=[0, 0, 1]), "cube", None),
            (cmd("create_cone", "a3 z3", radius=1), "cone", None),
            (cmd("create_cylinder", "a3 z3", radius=1), "cylinder", None),
            (cmd("create_sphere", "a3", radius=1), "sphere", None),
            (cmd("create_section", o="cube slice"), "polygon", None),
            (cmd("create_cube_net", length=4), "paths", None),
            (cmd("create_cuboid_net", length=4, width=3, height=2), "paths", None),
            (cmd("measure_length", o="segment"), "measurement", 3),
            (cmd("measure_distance", "a d"), "measurement", 5),
            (cmd("measure_point_distance", "a3", "through"), "measurement", 5**.5),
            (cmd("measure_object_distance", o="through yz"), "measurement", 2),
            (cmd("measure_vector_angle", "a b a c"), "measurement", 90),
            (cmd("measure_line_angle", o="horizontal vertical"), "measurement", 90),
            (cmd("measure_line_plane_angle", o="through xy"), "measurement", 90),
            (cmd("measure_plane_angle", o="xy yz"), "measurement", 90),
            (cmd("measure_perimeter", o="triangle"), "measurement", 12),
            (cmd("measure_area", o="triangle"), "measurement", 6),
            (cmd("measure_volume", o="sphere"), "measurement", 32 * pi / 3),
            (cmd("translate", "a", direction=[7, 6]), "point", [7, 6]),
            (cmd("reflect_line", "c", "horizontal"), "point", [0, -3]),
            (cmd("reflect_center", "a b"), "point", [8, 0]),
            (cmd("rotate", "b a", angle=90), "point", [0, 4]),
            (cmd("dilate", "b a", factor=-2), "point", [-8, 0]),
            (cmd("reflect_plane", "e3", "xy"), "point", [1, 1, -5]),
            (cmd("transform_object", o="triangle", mode="translate", direction=[10, 2]), "polygon", None),
            (cmd("create_function_graph", expression="x^2", x_range=[-3, 3]), "function", None),
            (cmd("create_graph_tangent", o="f1", x=1), "function", None),
            (cmd("create_graph_asymptotes", o="reciprocal"), "function", None),
            (cmd("create_graph_intersection", o="f1 f2"), "point", [1, 1]),
            (cmd("create_integral_region", o="f1 f2", x_range=[0, 2]), "area_between", None),
            (cmd("mark_angle", "b a d"), "angle", None),
            (cmd("mark_right_angle", "b a c"), "angle", None),
            (cmd("mark_equal_segments", "a b c d"), "equal_segments", None),
            (cmd("highlight_object", o="triangle"), "update", "#ea580c"),
            (cmd("set_visibility", o="triangle", visible=False), "update", True),
        ]
        self.assertEqual({command["tool"] for command, _, _ in cases}, set(TOOLS))
        from unittest.mock import patch
        from orchestrator.llm_client import LLMClient
        with patch.object(LLMClient, "generate_json", side_effect=AssertionError("LLM called")):
            seeded = self.run_commands(*setup)
            ids = {row["key"]: row["object_id"] for row in seeded["results"]}
            for command, kind, expected in cases:
                with self.subTest(tool=command["tool"]):
                    with self.state.canvas_transaction("construction"):
                        if command["tool"] == "create_section":
                            cube = self.run_commands(dict(tool="create_cube", points=[ids[key] for key in ("a3", "b3", "d3", "c3")],
                                                          normal=[0, 0, 1]))
                            ids["cube"] = cube["results"][0]["object_id"]
                        resolved = {**command, **{
                            field: [ids[ref[1:]] for ref in command[field]]
                            for field in ("points", "objects") if field in command
                        }}
                        result = self.run_commands(resolved)
                        entry = result["results"][-1]
                        refs = [ids[ref[1:]] for ref in command.get("points", []) + command.get("objects", [])]
                        self.assertEqual(entry["dependencies"], list(dict.fromkeys(refs)))
                        relation = TOOLS[command["tool"]].relation
                        self.assertEqual([item["type"] for item in entry["constraints"]], [relation] if relation else [])
                        snapshot = self.state.get_state("construction")
                        source = refs[0] if refs else None
                        source_point = snapshot["geometry_registry"]["points"].get(source)
                        actual_dimension = (
                            f"{len(source_point['coordinates'])}d" if source_point
                            else snapshot["canvas_objects"][source]["dimension"] if source
                            else TOOLS[command["tool"]].dimensions[0]
                        )
                        opposite_dimension = "3d" if actual_dimension == "2d" else "2d"
                        with self.assertRaises(GeometryCommandError) as wrong_dimension:
                            self.run_commands({**resolved, "dimension": opposite_dimension})
                        self.assertEqual(wrong_dimension.exception.code, "dimension_mismatch")
                        if kind == "measurement":
                            self.assertAlmostEqual(entry["value"], expected)
                        else:
                            obj = self.state.get_object("construction", entry["object_id"])
                            if kind == "update":
                                self.assertEqual(obj.get("hidden") if isinstance(expected, bool) else obj["color"], expected)
                            else:
                                self.assertEqual(obj["kind"], kind)
                            if kind == "point" and expected:
                                for value, target in zip(obj["position"], expected):
                                    self.assertAlmostEqual(value, target)
                    with self.assertRaises(GeometryCommandError) as invalid:
                        self.run_commands({**command, "unknown_field": True})
                    self.assertEqual(invalid.exception.code, "invalid_input")
                    ref_fields = [field for field in ("points", "objects") if command.get(field)]
                    if ref_fields:
                        field = ref_fields[0]
                        missing = {**resolved, field: ["absent", *resolved[field][1:]]}
                        with self.assertRaises(GeometryCommandError) as absent:
                            self.run_commands(missing)
                        self.assertEqual(absent.exception.code, "object_not_found")

    def test_api_contract_and_conflicting_revision(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from controller import xuly_chatbot
        from main import app
        from geometry_validator.geometry_commands import TOOLS

        client = TestClient(app)
        with patch.object(xuly_chatbot, "state_manager", self.state):
            catalog = client.get("/geometry/tools")
            self.assertEqual(catalog.status_code, 200)
            self.assertEqual({item["name"] for item in catalog.json()}, set(TOOLS))
            payload = {"conversation_id": "construction", "expected_revision": 0,
                       "commands": [{"tool": "create_point", "coordinates": [1, 2]}]}
            success = client.post("/geometry/commands", json=payload)
            self.assertEqual(success.status_code, 200, success.text)
            self.assertEqual(success.json()["canvas_revision"], 1)
            conflict = client.post("/geometry/commands", json=payload)
            self.assertEqual(conflict.status_code, 409, conflict.text)
            self.assertEqual(conflict.json()["detail"]["code"], "revision_conflict")

    def test_chat_dispatches_validated_plan_and_records_dependency(self):
        from unittest.mock import patch
        from controller import xuly_chatbot
        from orchestrator.orchestrator import validate_plan

        plan = validate_plan({"geometry_commands": [
            {"tool": "create_point", "key": "a", "coordinates": [0, 0]},
            {"tool": "create_point", "key": "b", "coordinates": [4, 0]},
            {"tool": "create_midpoint", "points": ["@a", "@b"], "label": "M"},
        ]})
        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot, "create_plan", return_value=plan,
        ):
            response = xuly_chatbot.xuly_thongtin("Dựng hình trung điểm minh họa.", "construction")
        a, b, middle = response["canvas"]["add"]
        self.assertEqual(middle["position"], [2, 0])
        self.assertEqual(self.state.get_dependent_object_ids("construction", a["id"]), [middle["id"]])
        self.assertEqual(middle["dependencies"], [a["id"], b["id"]])

    def test_legacy_source_update_refreshes_command_without_changing_ids(self):
        from geometry_validator.geometry_commands import refresh_command_dependents

        result = self.run_commands(
            dict(tool="create_point", key="a", coordinates=[0, 0]),
            dict(tool="create_point", key="b", coordinates=[4, 0]),
            dict(tool="create_midpoint", key="mid", points=["@a", "@b"]),
            dict(tool="create_circle", points=["@mid"], radius=2),
        )
        a, _, midpoint, circle = result["canvas"]["add"]
        before = self.state.get_state("construction")
        with self.state.canvas_transaction("construction") as commit:
            self.state.update_object("construction", a["id"], {"position": [0, 2]})
            changed = refresh_command_dependents(self.state, "construction", before)
            commit()
        self.assertEqual([obj["id"] for obj in changed], [midpoint["id"], circle["id"]])
        self.assertEqual(changed[0]["position"], [2, 1])
        self.assertEqual(changed[1]["center"], [2, 1])

    def test_composed_right_triangle_uses_existing_coordinates_and_marks_corner(self):
        result = self.run_commands(
            dict(tool="create_point", key="a", coordinates=[0, 0], label="A"),
            dict(tool="create_point", key="b", coordinates=[4, 0], label="B"),
            dict(tool="create_line", key="base", points=["@a", "@b"]),
            dict(tool="create_perpendicular_line", key="height", points=["@a"], objects=["@base"]),
            dict(tool="create_point_on_object", key="c", objects=["@height"], t=3, label="C"),
            dict(tool="create_triangle", key="triangle", points=["@a", "@b", "@c"]),
            dict(tool="mark_right_angle", points=["@b", "@a", "@c"]),
            dict(tool="measure_area", objects=["@triangle"]),
        )
        marker = result["canvas"]["add"][-1]
        self.assertEqual(marker["points"], ["B", "A", "C"])
        self.assertEqual(marker["coordinates"]["C"], [0, 3])
        self.assertEqual(result["results"][-1]["value"], 6)
        self.assertEqual(result["canvas"]["add"][3]["dependencies"],
                         [result["canvas"]["add"][0]["id"], result["canvas"]["add"][2]["id"]])

    def test_numeric_edges_and_degenerate_geometry(self):
        points = [
            dict(tool="create_point", key=key, coordinates=pos)
            for key, pos in {
                "a": [0, 0], "b": [4, 0], "m": [2, 0], "above": [0, 3], "upper_right": [4, 3],
                "a3": [0, 0, 0], "b3": [4, 0, 0], "c3": [0, 4, 0], "p3": [0, 0, 2],
            }.items()
        ]
        sources = [
            *points,
            dict(tool="create_ray", key="ray", points=["@a", "@b"]),
            dict(tool="create_segment", key="segment", points=["@a", "@b"]),
            dict(tool="create_circle", key="circle", points=["@a"], radius=2),
            dict(tool="create_line", key="line3", points=["@a3", "@b3"]),
            dict(tool="create_plane", key="plane", points=["@a3", "@b3", "@c3"]),
        ]
        cases = [
            (dict(tool="create_point", coordinates=[float("inf"), 0]), "invalid_input"),
            (dict(tool="create_point", coordinates=[1, 2, 3], dimension="2d"), "dimension_mismatch"),
            (dict(tool="create_midpoint", points=["@a", "@b"]), "point_collision"),
            (dict(tool="create_segment", points=["@a", "@a"]), "degenerate_geometry"),
            (dict(tool="create_segment_with_length", points=["@a"], direction=[0, 1], length=0), "invalid_input"),
            (dict(tool="create_point_on_object", objects=["@ray"], t=-1), "no_unique_solution"),
            (dict(tool="create_point_on_object", objects=["@segment"], t=1.1), "no_unique_solution"),
            (dict(tool="create_point_on_object", objects=["@circle"], t=0), "wrong_object_type"),
            (dict(tool="create_perpendicular_line", points=["@p3"], objects=["@line3"]), "no_unique_solution"),
            (dict(tool="intersect_line_plane", objects=["@line3", "@plane"]), "no_unique_solution"),
            (dict(tool="create_tangent", points=["@b"], objects=["@circle"]), "no_unique_solution"),
            (dict(tool="create_circumcircle", points=["@a", "@b", "@m"]), "degenerate_geometry"),
            (dict(tool="create_incircle", points=["@a", "@b", "@m"]), "degenerate_geometry"),
            (dict(tool="create_tetrahedron", points=["@a3", "@b3", "@c3", "@a3"]), "degenerate_geometry"),
            (dict(tool="create_polygon", points=["@a", "@upper_right", "@above", "@b"]), "degenerate_geometry"),
            (dict(tool="create_circle", points=["@a3"], radius=2), "no_unique_solution"),
            (dict(tool="rotate", points=["@p3", "@a3"], angle=75), "no_unique_solution"),
            (dict(tool="dilate", points=["@above", "@a"], factor=0), "degenerate_geometry"),
            (dict(tool="mark_right_angle", points=["@a", "@above", "@b"]), "degenerate_geometry"),
            (dict(tool="mark_equal_segments", points=["@a", "@above", "@a", "@b"]), "degenerate_geometry"),
        ]
        for command, code in cases:
            with self.subTest(command=command):
                with self.assertRaises(GeometryCommandError) as raised:
                    self.run_commands(*sources, command)
                self.assertEqual(raised.exception.code, code, raised.exception)
                self.assertFalse(self.state.get_state("construction")["canvas_objects"])

    def test_section_on_cube_face_reuses_vertex_ids(self):
        result = self.run_commands(
            dict(tool="create_point", key="a", coordinates=[0, 0, 0]),
            dict(tool="create_point", key="b", coordinates=[2, 0, 0]),
            dict(tool="create_point", key="d", coordinates=[0, 2, 0]),
            dict(tool="create_cube", key="cube", points=["@a", "@b", "@d"], normal=[0, 0, 1]),
            dict(tool="create_plane", key="plane", points=["@a", "@b", "@d"]),
            dict(tool="create_section", key="face", objects=["@cube", "@plane"]),
            dict(tool="measure_area", objects=["@face"]),
            dict(tool="measure_area", objects=["@cube"]),
        )
        cube, _, face = result["canvas"]["add"][-3:]
        self.assertEqual(set(face["point_ids"].values()), {cube["point_ids"][name] for name in cube["base_order"]})
        self.assertEqual(face["generated_point_ids"], [])
        self.assertEqual(result["results"][-2]["value"], 4)
        self.assertEqual(result["results"][-1]["value"], 24)



    def test_chat_draws_explicit_segment_and_midpoint_without_model_plan(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["construction"]},
                {"geometry_commands": [{"tool": "create_segment", "points": [[0, 0], [6, 0]]}]},
            ],
        ) as generate:
            response = xuly_chatbot.xuly_thongtin(
                "Vẽ đoạn thẳng AB với A(0,0), B(6,0). Dựng trung điểm M của AB.",
                "construction",
            )
        self.assertTrue(response["success"], response)
        generate.assert_not_called()
        a, b, segment, midpoint = response["canvas"]["add"]
        self.assertEqual([(obj["label"], obj["position"]) for obj in (a, b, midpoint)],
                         [("A", [0, 0]), ("B", [6, 0]), ("M", [3, 0])])
        self.assertEqual(segment["point_ids"], {"A": a["id"], "B": b["id"]})
        self.assertEqual(midpoint["dependencies"], [a["id"], b["id"]])

    def test_explicit_segment_parser_respects_labels_order_and_request_scope(self):
        from orchestrator.problem_context import plan_explicit_segment

        plan = plan_explicit_segment(
            "Vẽ đoạn A1 B′ với B′(-2.5; 4; 0) và A1(1;2;3), rồi dựng trung điểm N của B′ A1."
        )
        a, b, segment, midpoint = plan["geometry_commands"]
        self.assertEqual((a["label"], a["coordinates"]), ("A1", [1, 2, 3]))
        self.assertEqual((b["label"], b["coordinates"]), ("B′", [-2.5, 4, 0]))
        self.assertEqual(segment["points"], ["@start", "@end"])
        self.assertEqual(midpoint["points"], segment["points"])
        for question in (
            "Vẽ đoạn AB với A(0,0), C(6,0).",
            "Vẽ đoạn AB với A(0,0), B(6,0). Dựng trung điểm M của AC.",
            "Vẽ đoạn AB với A(0,0), B(6,0) và tính độ dài AB.",
        ):
            self.assertIsNone(plan_explicit_segment(question))

    def test_chat_builds_three_altitudes_and_orthocenter(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["construction"]},
                {"geometry_commands": [{"tool": "create_orthocenter", "points": ["A", "B", "C"], "label": "H"}]},
            ],
        ) as generate:
            reply = xuly_chatbot.xuly_thongtin(
                "Vẽ tam giác ABC bất kỳ. Dựng ba đường cao và trực tâm H.", "construction",
            )
        self.assertTrue(reply["success"], reply)
        generate.assert_not_called()
        by_label = {obj["label"]: obj for obj in reply["canvas"]["add"]}
        triangle = by_label["ABC"]
        center = by_label["H"]["position"]
        visible = [obj for obj in reply["canvas"]["add"] if not obj.get("hidden")]
        markers = {obj["point_ids"][obj["points"][1]]: obj for obj in visible if obj["kind"] == "angle"}
        self.assertEqual(len(markers), 3)
        self.assertTrue(all(marker["right_angle"] for marker in markers.values()))
        altitudes = {
            obj["geometry_command"]["points"][0]: obj for obj in visible if obj["kind"] == "line"
        }
        self.assertTrue(all(obj["extent"] == "segment" for obj in altitudes.values()))
        self.assertEqual(set(altitudes), set(triangle["point_ids"].values()))
        for name, point_id in triangle["point_ids"].items():
            a, b = [value for label, value in triangle["coordinates"].items() if label != name]
            altitude = altitudes[point_id]
            vertex, direction_point = altitude["points"]
            foot_id = altitude["geometry_command"]["points"][1]
            self.assertEqual(markers[foot_id]["coordinates"][markers[foot_id]["points"][1]], direction_point)
            facing_edge = [end - start for start, end in zip(a, b)]
            direction = [end - start for start, end in zip(vertex, direction_point)]
            to_center = [end - start for start, end in zip(vertex, center)]
            self.assertAlmostEqual(sum(u * v for u, v in zip(facing_edge, direction)), 0)
            self.assertAlmostEqual(sum(u * v for u, v in zip(facing_edge, to_center)), 0)
            parameter = sum(u * (p - start) for u, p, start in zip(facing_edge, direction_point, a))
            parameter /= sum(u * u for u in facing_edge)
            self.assertGreater(parameter, 0)
            self.assertLess(parameter, 1)

    def test_altitudes_reuse_existing_obtuse_triangle_and_update_orthocenter(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        initial = self.run_commands(
            {"tool": "create_point", "key": "a", "label": "A", "coordinates": [1, 4]},
            {"tool": "create_point", "key": "b", "label": "B", "coordinates": [-6, 2]},
            {"tool": "create_point", "key": "c", "label": "C", "coordinates": [8, -1]},
            {"tool": "create_triangle", "points": ["@a", "@b", "@c"], "label": "ABC"},
            {"tool": "create_centroid", "points": ["@a", "@b", "@c"], "label": "G"},
        )
        a, _, _, triangle, centroid = initial["canvas"]["add"]
        question = "Vẽ tam giác ABC bất kỳ. Dựng ba đường cao và trực tâm H."
        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần LLM"),
        ):
            response = xuly_chatbot.xuly_thongtin(question, "construction")
            repeat = xuly_chatbot.xuly_thongtin(question, "construction")
        self.assertTrue(response["success"], response)
        added = response["canvas"]["add"]
        center, = [obj for obj in added if obj["label"] == "H"]
        self.assertEqual(center["label"], "H")
        self.assertGreater(center["position"][1], 4)
        self.assertTrue(all(obj["kind"] != "polygon" for obj in added))
        self.assertEqual(repeat["canvas"], {"add": [], "update": [], "remove": []})
        self.assertEqual(self.state.get_object("construction", triangle["id"]), triangle)
        self.assertEqual(self.state.get_object("construction", centroid["id"]), centroid)

        moved = self.run_commands({"tool": "move_point", "points": [a["id"]], "coordinates": [2, 5]})
        updated = {obj["id"]: obj for obj in moved["canvas"]["update"]}
        self.assertNotEqual(updated[center["id"]]["position"], center["position"])
        self.assertEqual(updated[center["id"]]["label"], "H")
        heights = {obj["id"] for obj in added if obj["kind"] == "line" and not obj.get("hidden")}
        markers = {obj["id"] for obj in added if obj.get("right_angle")}
        self.assertTrue(heights | markers <= updated.keys())
        self.assertTrue(all(updated[key]["extent"] == "segment" for key in heights))
        self.assertTrue(all(updated[key]["right_angle"] for key in markers))

    def test_right_triangle_uses_existing_vertex_as_orthocenter(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        self.run_commands(
            {"tool": "create_point", "key": "a", "label": "A", "coordinates": [0, 0]},
            {"tool": "create_point", "key": "b", "label": "B", "coordinates": [4, 0]},
            {"tool": "create_point", "key": "c", "label": "C", "coordinates": [0, 3]},
            {"tool": "create_triangle", "points": ["@a", "@b", "@c"], "label": "ABC"},
        )
        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần LLM"),
        ):
            reply = xuly_chatbot.xuly_thongtin("Dựng ba đường cao và trực tâm H của tam giác ABC.", "construction")
        self.assertTrue(reply["success"], reply)
        self.assertIn("Trực tâm H trùng với đỉnh A", reply["message"]["content"])
        visible = [obj for obj in reply["canvas"]["add"] if not obj.get("hidden")]
        self.assertEqual(len([obj for obj in visible if obj["kind"] == "line" and obj["extent"] == "segment"]), 3)
        self.assertEqual(len([obj for obj in visible if obj.get("right_angle")]), 2)
        points = self.state.get_state("construction")["geometry_registry"]["point_labels"]
        self.assertEqual(set(points), {"A", "B", "C", "D"})

    def test_chat_shows_unsupported_tool_error_in_message(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["construction"]},
                {"geometry_commands": [{"tool": "create_orthocenter", "points": ["A", "B", "C"]}]},
            ],
        ):
            reply = xuly_chatbot.xuly_thongtin("Dựng trực tâm.", "construction")
        self.assertFalse(reply["success"])
        self.assertIn("create_orthocenter", reply["message"]["content"])
        self.assertEqual(reply["canvas"]["add"], [])

    def test_redrawing_altitudes_hides_previous_infinite_lines_and_reuses_h(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        setup = [
            {"tool": "create_point", "key": key, "label": key.upper(), "coordinates": xy}
            for key, xy in zip("abc", ([0, 0], [6, 0], [2, 4]))
        ]
        setup.append({"tool": "create_triangle", "label": "ABC", "points": ["@a", "@b", "@c"]})
        for i, (vertex, side) in enumerate(zip("abc", ("bc", "ac", "ab"))):
            setup.extend((
                {"tool": "create_line", "key": f"side{i}", "points": [f"@{name}" for name in side]},
                {"tool": "set_visibility", "objects": [f"@side{i}"], "visible": False},
                {"tool": "create_perpendicular_line", "key": f"height{i}", "label": f"Đường cao từ {vertex.upper()}",
                 "points": [f"@{vertex}"], "objects": [f"@side{i}"]},
            ))
        setup.append({"tool": "create_line_intersection", "objects": ["@height0", "@height1"], "label": "H"})
        before = self.run_commands(*setup)["canvas"]["add"]
        center = next(obj for obj in before if obj["label"] == "H")
        old_heights = {obj["id"] for obj in before if obj.get("geometry_command", {}).get("tool") == "create_perpendicular_line"}
        with patch.object(xuly_chatbot, "state_manager", self.state):
            reply = xuly_chatbot.xuly_thongtin("Dựng ba đoạn đường cao và trực tâm H của tam giác ABC.", "construction")
        self.assertTrue(reply["success"], reply)
        self.assertEqual({obj["id"] for obj in reply["canvas"]["update"] if obj.get("hidden")}, old_heights)
        objects = self.state.get_state("construction")["canvas_objects"]
        self.assertEqual([obj["id"] for obj in objects.values() if obj["label"] == "H"], [center["id"]])
        self.assertEqual(len([obj for obj in reply["canvas"]["add"] if obj.get("right_angle")]), 3)

    def test_chat_constructs_circle_point_and_tangent_without_invalid_perpendicular_plan(self):
        from math import dist
        from unittest.mock import patch
        from controller import xuly_chatbot

        question = "Vẽ đường tròn tâm O(0,0), bán kính 4. Lấy điểm A trên đường tròn và dựng tiếp tuyến d tại A."
        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["construction"]},
                {"geometry_commands": [{"tool": "create_perpendicular_line", "points": ["O", "A"]}]},
            ],
        ) as generate:
            reply = xuly_chatbot.xuly_thongtin(question, "construction")
            repeat = xuly_chatbot.xuly_thongtin(question, "construction")
        self.assertTrue(reply["success"], reply)
        self.assertTrue(repeat["success"], repeat)
        self.assertEqual(repeat["canvas"], {"add": [], "update": [], "remove": []})
        generate.assert_not_called()
        o, circle, a, tangent = reply["canvas"]["add"]
        self.assertEqual((o["label"], o["position"]), ("O", [0, 0]))
        self.assertEqual((circle["radius"], circle["dependencies"]), (4, [o["id"]]))
        self.assertEqual(a["label"], "A")
        self.assertAlmostEqual(dist(a["position"], o["position"]), 4)
        self.assertEqual(tangent["label"], "d")
        self.assertEqual(tangent["dependencies"], [a["id"], circle["id"]])
        self.assertEqual(tangent["geometry_command"]["tool"], "create_tangent")

        moved = self.run_commands({"tool": "move_point", "points": [a["id"]], "coordinates": [0, 8]})
        updated = {obj["id"]: obj for obj in moved["canvas"]["update"]}
        point = updated[a["id"]]["position"]
        first, last = updated[tangent["id"]]["points"]
        self.assertAlmostEqual(dist(point, o["position"]), 4)
        self.assertEqual(first, point)
        self.assertAlmostEqual(sum((x - origin) * (b - a) for x, origin, a, b in zip(point, o["position"], first, last)), 0)

    def test_chat_shows_command_index_and_invalid_fields_when_planner_fails(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["construction"]},
                {"geometry_commands": [{"tool": "create_perpendicular_line", "points": ["O", "A"]}]},
            ],
        ):
            reply = xuly_chatbot.xuly_thongtin("Hãy dựng thêm một đường vuông góc.", "construction")
        self.assertFalse(reply["success"])
        message = reply["message"]["content"]
        for detail in ("lập kế hoạch", "Lệnh #1", "invalid_input", "create_perpendicular_line",
                       "`points` (cần tối đa 1 phần tử, nhận 2)", "`objects` (thiếu trường bắt buộc)"):
            self.assertIn(detail, message)
        self.assertEqual(reply["errors"][0]["command_index"], 0)
        self.assertEqual(reply["canvas"], {"add": [], "update": [], "remove": []})

    def test_chat_reports_runtime_tangent_failure_and_rolls_back(self):
        from unittest.mock import patch
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.state), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["construction"]},
                {"geometry_commands": [
                    {"tool": "create_point", "key": "center", "label": "O", "coordinates": [0, 0]},
                    {"tool": "create_circle", "key": "circle", "points": ["@center"], "radius": 4},
                    {"tool": "create_point", "key": "inside", "label": "A", "coordinates": [1, 0]},
                    {"tool": "create_tangent", "points": ["@inside"], "objects": ["@circle"]},
                ]},
            ],
        ):
            reply = xuly_chatbot.xuly_thongtin("Dựng thử tiếp tuyến tại A với hình này.", "construction")
        self.assertFalse(reply["success"])
        message = reply["message"]["content"]
        for detail in ("dựng hình", "Lệnh #4", "create_tangent", "no_unique_solution", "Điểm trong đường tròn"):
            self.assertIn(detail, message)
        self.assertEqual(self.state.get_state("construction")["canvas_objects"], {})
