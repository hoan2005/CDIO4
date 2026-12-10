"""Regressions for transactional and incremental Canvas edits."""
import unittest
from unittest.mock import patch

from geometry_validator.geometry_commands import GeometryCommandError, run_geometry_commands
from state.state_manager import StateManager


class DynamicGeometryTests(unittest.TestCase):
    def setUp(self):
        self.manager = StateManager()

    def run_commands(self, *commands, revision=None):
        return run_geometry_commands(self.manager, "drag", list(commands), revision)

    def point(self, key, position):
        return dict(tool="create_point", key=key, label=key.upper(), coordinates=position)

    def move(self, key, position, revision=None):
        return self.run_commands(dict(tool="move_point", points=[key], coordinates=position), revision=revision)

    def test_midpoint_incremental_undo_and_redo(self):
        created = self.run_commands(
            self.point("a", [0, 0]), self.point("b", [4, 0]),
            self.point("c", [0, 4]), self.point("d", [4, 4]),
            dict(tool="create_midpoint", points=["@a", "@b"]),
            dict(tool="create_midpoint", points=["@c", "@d"]),
        )
        a, _, _, _, m, n = created["canvas"]["add"]
        from geometry_validator.geometry_commands import compute
        with patch("geometry_validator.geometry_commands.compute", wraps=compute) as evaluator:
            moved = self.move(a["id"], [0, 2], created["canvas_revision"])
        self.assertEqual([call.args[0]["tool"] for call in evaluator.call_args_list], ["create_midpoint"])
        self.assertEqual({item["id"] for item in moved["canvas"]["update"]}, {a["id"], m["id"]})
        self.assertEqual(self.manager.get_object("drag", n["id"])["position"], [2, 4])
        with self.assertRaises(GeometryCommandError):
            self.move(a["id"], [0, 3], created["canvas_revision"])
        undone = self.run_commands(dict(tool="undo"))
        self.assertGreater(undone["canvas_revision"], moved["canvas_revision"])
        self.assertEqual(self.manager.get_object("drag", m["id"])["position"], [2, 0])
        self.run_commands(dict(tool="redo"))
        self.assertEqual(self.manager.get_object("drag", m["id"])["position"], [2, 1])
        self.move(a["id"], [0, 1])
        self.assertEqual(self.manager.get_object("drag", m["id"])["position"], [2, .5])

    def test_fixed_length_and_rejected_degeneracy(self):
        result = self.run_commands(self.point("a", [0, 0]), self.point("b", [4, 0]),
                                   dict(tool="create_segment", points=["@a", "@b"]))
        a, b, _ = result["canvas"]["add"]
        self.manager.set_constraint("drag", "ab", {
            "type": "segment_length", "segment": ["A", "B"], "length": 4, "provenance": "problem_given",
        })
        self.move(b["id"], [0, 10])
        self.assertEqual(self.manager.get_object("drag", b["id"])["position"], [0, 4])
        before = self.manager.get_state("drag")
        with self.assertRaises(GeometryCommandError):
            self.move(b["id"], [0, 0])
        self.assertEqual(self.manager.get_state("drag"), before)

    def test_right_angle_and_parallel_cover_stored_hard_constraints(self):
        result = self.run_commands(self.point("a", [0, 0]), self.point("b", [4, 0]),
                                   self.point("c", [0, 3]), self.point("d", [4, 3]))
        a, b, c, d = [point["id"] for point in result["canvas"]["add"]]
        self.manager.set_constraint("drag", "right", {
            "type": "right_triangle", "points": ["A", "B", "C"], "right_angle_at": "A",
            "enforcement": "hard",
        })
        self.manager.set_constraint("drag", "parallel", {
            "type": "parallel_lines", "line_1": ["A", "B"], "line_2": ["C", "D"],
            "enforcement": "hard",
        })
        self.move(d, [6, 5])
        self.assertEqual(self.manager.get_object("drag", d)["position"], [6, 3])
        self.move(b, [8, 1])
        self.assertEqual(self.manager.get_object("drag", b)["position"], [8, 0])
        state = self.manager.get_state("drag")
        self.assertEqual({item["status"] for item in state["constraints"].values()}, {"verified"})
        self.assertEqual(state["geometry_registry"]["points"][a]["coordinates"], [0, 0])
        self.assertEqual(state["geometry_registry"]["points"][c]["coordinates"], [0, 3])

    def test_point_on_circle_moves_and_retains_parameter_after_center_moves(self):
        result = self.run_commands(
            self.point("a", [0, 0]),
            dict(tool="create_circle", points=["@a"], radius=2, key="circle"),
            dict(tool="create_point_on_circle", objects=["@circle"], angle=0),
        )
        center, circle, point = result["canvas"]["add"]
        self.assertEqual(result["point_modes"][point["id"]], "on_object")
        self.move(point["id"], [0, 9])
        self.assertAlmostEqual(self.manager.get_object("drag", point["id"])["position"][1], 2)
        self.move(center["id"], [3, 4])
        moved = self.manager.get_object("drag", point["id"])["position"]
        self.assertAlmostEqual(moved[0], 3)
        self.assertAlmostEqual(moved[1], 6)
        self.assertEqual(self.manager.get_object("drag", circle["id"])["radius"], 2)

    def test_square_and_cube_keep_shape_and_generated_ids(self):
        from math import dist

        result = self.run_commands(self.point("a", [0, 0]), self.point("b", [2, 0]),
                                   dict(tool="create_square", points=["@a", "@b"]))
        _, b, square = result["canvas"]["add"]
        self.move(b["id"], [4, 1])
        obj = self.manager.get_object("drag", square["id"])
        self.assertEqual(obj["generated_point_ids"], square["generated_point_ids"])
        sides = list(obj["coordinates"].values())
        self.assertEqual(len({round(dist(x, y), 8) for x, y in zip(sides, sides[1:] + sides[:1])}), 1)

        result = self.run_commands(
            self.point("e", [0, 0, 0]), self.point("f", [2, 0, 0]), self.point("g", [0, 2, 0]),
            dict(tool="create_cube", points=["@e", "@f", "@g"], normal=[0, 0, 1]),
        )
        _, f, _, cube = result["canvas"]["add"]
        self.move(f["id"], [-2, 0, 0])
        obj = self.manager.get_object("drag", cube["id"])
        self.assertEqual(obj["generated_point_ids"], cube["generated_point_ids"])
        self.assertEqual(obj["height"], 2)
        self.assertEqual(len(obj["vertices"]), 8)
        before = self.manager.get_state("drag")
        with self.assertRaises(GeometryCommandError):
            self.move(f["id"], [-3, 0, 0])
        self.assertEqual(self.manager.get_state("drag"), before)

    def test_intersection_disappearing_rolls_back_and_derived_cannot_drag(self):
        result = self.run_commands(
            self.point("a", [0, 0]), self.point("b", [4, 0]),
            self.point("c", [1, 2]), self.point("d", [3, -2]),
            dict(tool="create_intersection", points=["@a", "@b", "@c", "@d"]),
        )
        _, _, _, d, intersection = result["canvas"]["add"]
        self.assertEqual(result["point_modes"][intersection["id"]], "derived")
        before = self.manager.get_state("drag")
        with self.assertRaisesRegex(GeometryCommandError, "điểm nguồn"):
            self.move(intersection["id"], [9, 3])
        with self.assertRaises(GeometryCommandError):
            self.move(d["id"], [3, 2])
        self.assertEqual(self.manager.get_state("drag"), before)

    def test_broken_graph_and_cycle_are_detected_by_id(self):
        from geometry_validator.dependency_graph import GeometryDependencyGraph

        for dependency in ("missing", "b"):
            state = {
                "geometry_registry": {"points": {}, "constructions": {}},
                "canvas_objects": {"a": {"dependencies": [dependency]}, "b": {"dependencies": ["a"]}},
            }
            with self.assertRaises(GeometryCommandError) as caught:
                GeometryDependencyGraph(state).dirty_order({"a"})
            self.assertEqual(caught.exception.code, "invalid_dependency")

    def test_fixed_legacy_id_and_hard_constraint_cannot_be_mutated_through_update(self):
        for label, position in (("A", [0, 0]), ("B", [4, 0])):
            self.manager.add_object("drag", {
                "id": "point_" + label, "kind": "point", "dimension": "2d", "label": label,
                "position": position, "coordinate_control": {label: {"fixed": label == "A"}},
            })
        self.manager.set_constraint("drag", "AB", {
            "type": "segment_length", "segment": ["A", "B"], "length": 4, "enforcement": "hard",
        })
        self.assertEqual(self.manager.canvas_metadata("drag")["point_modes"], {"point_A": "fixed", "point_B": "constrained"})
        self.move("point_B", [0, 8])
        with self.assertRaises(GeometryCommandError):
            self.move("point_A", [1, 0])
        with self.assertRaises(GeometryCommandError):
            with self.manager.canvas_transaction("drag") as commit:
                self.manager.update_object("drag", "point_B", {"position": [0, 2]})
                commit()
        self.assertEqual(self.manager.get_object("drag", "point_B")["position"], [0, 4])

    def test_delete_rename_and_history_keep_ids_and_dependencies(self):
        created = self.run_commands(self.point("a", [0, 0]), self.point("b", [4, 0]),
                                    dict(tool="create_midpoint", points=["@a", "@b"]))
        a, _, midpoint = created["canvas"]["add"]
        self.run_commands(dict(tool="rename_object", target_id=a["id"], label="X"))
        self.assertIn(a["id"], self.manager.get_object("drag", midpoint["id"])["dependencies"])
        result = self.run_commands(dict(tool="delete_object", target_id=a["id"]))
        self.assertEqual(set(result["canvas"]["remove"]), {a["id"], midpoint["id"]})
        self.run_commands(dict(tool="undo"))
        self.move(a["id"], [0, 4])
        self.assertEqual(self.manager.get_object("drag", midpoint["id"])["position"], [2, 2])

    def test_http_move_passes_numeric_engine_and_makes_no_llm_call(self):
        import httpx
        from asyncio import run
        from main import app
        from controller import xuly_chatbot

        data = self.run_commands(self.point("a", [0, 0]))
        point = data["canvas"]["add"][0]["id"]

        async def exercise():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/geometry/commands", json={
                    "conversation_id": "drag", "expected_revision": data["canvas_revision"],
                    "commands": [{"tool": "move_point", "points": [point], "coordinates": [2, 3]}],
                })
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["canvas"]["update"][0]["position"], [2, 3])
                snapshot = await client.get("/geometry/canvas/drag")
                self.assertEqual(snapshot.json()["canvas_revision"], response.json()["canvas_revision"])

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(xuly_chatbot, "llm_client") as llm:
            run(exercise())
            self.assertEqual(llm.mock_calls, [])

    def test_fixed_length_tool_endpoint_can_drag_without_changing_identity(self):
        from math import dist

        result = self.run_commands(self.point("a", [0, 0]), dict(
            tool="create_segment_with_length", points=["@a"], direction=[1, 0], length=4,
        ))
        a, segment = result["canvas"]["add"]
        endpoint, = segment["generated_point_ids"]
        self.assertEqual(result["point_modes"][endpoint], "constrained")
        self.move(endpoint, [0, 20])
        new_segment = self.manager.get_object("drag", segment["id"])
        self.assertEqual(new_segment["generated_point_ids"], [endpoint])
        self.assertEqual(new_segment["points"], [[0, 0], [0, 4]])
        self.move(a["id"], [2, 0])
        self.assertEqual(dist(*self.manager.get_object("drag", segment["id"])["points"]), 4)

    def test_simple_chat_move_reuses_geometry_mutation_without_llm(self):
        from controller import xuly_chatbot

        created = self.run_commands(self.point("a", [0, 0]), self.point("b", [4, 0]),
                                    dict(tool="create_midpoint", points=["@a", "@b"]))
        a, _, m = created["canvas"]["add"]
        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(xuly_chatbot, "llm_client") as llm:
            reply = xuly_chatbot.xuly_thongtin("Dời điểm A đến (0, 2).", "drag")
            self.assertTrue(reply["success"], reply)
            self.assertEqual({obj["id"]: obj["position"] for obj in reply["canvas"]["update"]},
                             {a["id"]: [0, 2], m["id"]: [2, 1]})
            self.assertGreater(reply["canvas_revision"], created["canvas_revision"])
            self.assertEqual(llm.mock_calls, [])

    def test_delete_crosses_legacy_shape_and_command_dependency(self):
        self.manager.add_object("drag", {
            "id": "a", "kind": "point", "label": "A", "dimension": "2d", "position": [0, 0],
        })
        self.manager.add_object("drag", {
            "id": "legacy", "kind": "polygon", "label": "ABC", "dimension": "2d",
            "vertices": ["A", "B", "C"], "coordinates": {"A": [0, 0], "B": [4, 0], "C": [2, 2]},
        })
        result = self.run_commands(dict(tool="transform_object", objects=["legacy"], mode="translate", direction=[12, 0]))
        image = result["canvas"]["add"][0]["id"]
        deleted = self.run_commands(dict(tool="delete_object", target_id="a"))
        self.assertEqual(set(deleted["canvas"]["remove"]), {"a", "legacy", image})

    def test_canvas_chat_command_prints_only_current_conversation(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from chemas.chatbot import ChatRequest
        from controller import xuly_chatbot
        from router.chatbot import gui_chatbot

        self.run_commands(self.point("a", [1, 2]))
        run_geometry_commands(self.manager, "other", [self.point("b", [3, 4])])
        self.manager.get_state("empty")
        for conversation in ("drag", "empty"):
            with self.subTest(conversation=conversation):
                before = self.manager.get_state(conversation)
                output = StringIO()
                with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
                    xuly_chatbot, "create_plan", side_effect=AssertionError("Không cần lập kế hoạch"),
                ), redirect_stdout(output):
                    response = gui_chatbot(ChatRequest(message="/canvas", conversation_id=conversation))
                self.assertTrue(response["success"])
                self.assertEqual(response["canvas"], {"add": [], "update": [], "remove": []})
                self.assertEqual(json.loads(output.getvalue()), {
                    "conversation_id": conversation,
                    "canvas_revision": before["canvas_revision"],
                    "canvas_objects": before["canvas_objects"],
                })
                self.assertEqual(self.manager.get_state(conversation), before)

    def test_normal_chat_request_prints_canvas_after_drawing(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from chemas.chatbot import ChatRequest
        from controller import xuly_chatbot
        from router.chatbot import gui_chatbot

        output = StringIO()
        with patch.object(xuly_chatbot, "state_manager", self.manager), redirect_stdout(output):
            response = gui_chatbot(ChatRequest(
                message="Vẽ đoạn AB với A(0,0) và B(6,0).",
                conversation_id="drag",
            ))
        self.assertTrue(response["success"], response)
        printed = json.loads(output.getvalue())
        self.assertEqual(printed["conversation_id"], "drag")
        self.assertEqual(printed["canvas_revision"], response["canvas_revision"])
        self.assertEqual(printed["canvas_objects"], {obj["id"]: obj for obj in response["canvas"]["add"]})

    def test_chat_reads_current_canvas_coordinates_after_api_move(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from chemas.chatbot import ChatRequest
        from controller import xuly_chatbot
        from router.chatbot import execute_geometry_commands, gui_chatbot
        from geometry_validator.geometry_commands import GeometryCommandRequest

        created = self.run_commands(self.point("a", [0, 0]))
        point_id = created["canvas"]["add"][0]["id"]
        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot, "create_plan", side_effect=AssertionError("Câu hỏi tọa độ Canvas không cần planner"),
        ), redirect_stdout(StringIO()):
            execute_geometry_commands(GeometryCommandRequest(conversation_id="drag", commands=[
                dict(tool="move_point", points=[point_id], coordinates=[2.5, -3]),
            ]))
            response = gui_chatbot(ChatRequest(
                conversation_id="drag", message="diem A co toa bao nhieu( sau khi sua)?",
            ))
        self.assertTrue(response["success"], response)
        self.assertIn("(2.5, -3)", response["message"]["content"])
        self.assertIn("trên Canvas", response["message"]["content"])
        self.assertEqual(response["canvas"], {"add": [], "update": [], "remove": []})

    def test_chat_disambiguates_point_coordinates_using_selection_or_id(self):
        from controller import xuly_chatbot
        from orchestrator.problem_context import canvas_coordinate_reference

        self.run_commands(self.point("a", [1, 2]))
        created = self.run_commands(self.point("a", [3, 4, 5]))
        selected = created["canvas"]["add"][0]["id"]
        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot, "create_plan", side_effect=AssertionError("Câu hỏi tọa độ Canvas không cần planner"),
        ):
            ask = "Tọa độ của điểm A hiện tại là bao nhiêu?"
            ambiguous = xuly_chatbot.xuly_thongtin(ask, "drag")
            resolved = xuly_chatbot.xuly_thongtin(ask, "drag", selected_object_ids=[selected])
            by_id = xuly_chatbot.xuly_thongtin(f"Cho tôi biết tọa độ của {selected} trên Canvas.", "drag")
            missing = xuly_chatbot.xuly_thongtin("diem Z co toa do bao nhieu?", "drag")
        self.assertFalse(ambiguous["success"])
        self.assertIn("Hãy chọn hình", ambiguous["message"]["content"])
        for response in (resolved, by_id):
            self.assertTrue(response["success"])
            self.assertIn("(3, 4, 5)", response["message"]["content"])
        self.assertFalse(missing["success"])
        self.assertIn("Không tìm thấy điểm Z", missing["message"]["content"])
        self.assertIsNone(canvas_coordinate_reference("Tìm tọa độ điểm A biết A là trung điểm của BC."))

    def test_chat_square_diagonals_and_drag_keep_construction(self):
        from math import dist
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần LLM"),
        ):
            reply = xuly_chatbot.xuly_thongtin(
                "Dựng hình vuông ABCD từ hai điểm tự do A(0,0), B(4,0). Vẽ hai đường chéo AC và BD.", "drag",
            )
        self.assertTrue(reply["success"], reply)
        a, b, square, ac, bd = reply["canvas"]["add"]
        refs = square["point_ids"]
        self.assertEqual(ac["point_ids"], {"A": a["id"], "C": refs["C"]})
        self.assertEqual(bd["point_ids"], {"B": b["id"], "D": refs["D"]})
        moved = self.move(refs["C"], [6, 4])
        self.assertEqual({obj["id"] for obj in moved["canvas"]["update"]}, {b["id"], square["id"], ac["id"], bd["id"]})
        polygon = self.manager.get_object("drag", square["id"])
        a_xy, b_xy, c_xy, d_xy = [polygon["coordinates"][name] for name in "ABCD"]
        self.assertEqual(c_xy, [6, 4])
        self.assertEqual(a_xy, [0, 0])
        for u, v in ((a_xy, b_xy), (b_xy, c_xy), (c_xy, d_xy), (d_xy, a_xy)):
            self.assertAlmostEqual(dist(u, v), dist(a_xy, b_xy))
        self.assertAlmostEqual(sum(x * y for x, y in zip(b_xy, d_xy)), 0)

    def test_chat_fixed_length_segment_and_edit_keep_fixed_anchor(self):
        from math import dist
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần LLM"),
        ):
            reply = xuly_chatbot.xuly_thongtin(
                "Vẽ đoạn thẳng AB có độ dài bằng 5, cố định điểm A tại (0,0), cho B tại (5,0).", "drag",
            )
            self.assertTrue(reply["success"], reply)
            anchor, segment = reply["canvas"]["add"]
            a, b = segment["point_ids"].values()
            self.assertEqual(a, anchor["id"])
            self.assertEqual(reply["point_modes"][a], "fixed")
            self.assertEqual(reply["point_modes"][b], "constrained")
            self.move(b, [0, 20])
            self.assertEqual(self.manager.get_object("drag", segment["id"])["points"], [[0, 0], [0, 5]])
            edited = xuly_chatbot.xuly_thongtin("sửa lại vị trí A và B sao cho đoạn thẳng AB có đọ dài đúng = 4", "drag")
        self.assertTrue(edited["success"], edited)
        self.assertEqual(self.manager.get_object("drag", segment["id"])["points"], [[0, 0], [0, 4]])
        with self.assertRaises(GeometryCommandError):
            self.move(a, [2, 3])
        self.move(b, [40, 0])
        self.assertEqual(dist(*self.manager.get_object("drag", segment["id"])["points"]), 4)

    def test_plain_segment_edit_persists_and_can_replace_its_own_length(self):
        from math import dist
        from controller import xuly_chatbot

        result = self.run_commands(self.point("a", [1, 1]), self.point("b", [3, 1]),
                                   dict(tool="create_segment", points=["@a", "@b"], label="AB"))
        a, b, segment = result["canvas"]["add"]
        with patch.object(xuly_chatbot, "state_manager", self.manager):
            for length in (5, 3, 3):
                reply = xuly_chatbot.xuly_thongtin(
                    f"Sửa lại vị trí A và B sao cho đoạn thẳng AB có độ dài đúng = {length}.", "drag",
                )
                self.assertTrue(reply["success"], reply)
                self.assertEqual(dist(*self.manager.get_object("drag", segment["id"])["points"]), length)
        self.move(b["id"], [1, 10])
        current = self.manager.get_object("drag", segment["id"])
        self.assertEqual(current["point_ids"], {"A": a["id"], "B": b["id"]})
        self.assertEqual(current["points"], [[1, 1], [1, 4]])
        self.assertEqual(self.manager.get_state("drag")["constraints"][f"segment_length:{segment['id']}"]["status"], "verified")

    def test_initial_square_can_be_requested_as_a_free_quadrilateral(self):
        from math import dist
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần LLM"),
        ):
            reply = xuly_chatbot.xuly_thongtin(
                "Vẽ tứ giác tự do ABCD ban đầu là hình vuông.", "drag",
            )
        self.assertTrue(reply["success"], reply)
        a, b, c, d, quadrilateral = reply["canvas"]["add"]
        self.assertEqual(quadrilateral["geometry_command"]["tool"], "create_polygon")
        self.assertEqual({reply["point_modes"][obj["id"]] for obj in (a, b, c, d)}, {"free"})
        self.move(c["id"], [6, 5])
        polygon = self.manager.get_object("drag", quadrilateral["id"])
        self.assertEqual(polygon["coordinates"]["C"], [6, 5])
        self.assertEqual(polygon["coordinates"]["B"], [4, 0])
        self.assertNotEqual(dist(polygon["coordinates"]["A"], polygon["coordinates"]["B"]),
                            dist(polygon["coordinates"]["B"], polygon["coordinates"]["C"]))

    def test_length_only_request_creates_a_fixed_anchor_and_free_direction(self):
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần LLM"),
        ):
            reply = xuly_chatbot.xuly_thongtin("Vẽ đoạn AB có độ dài 4.", "drag")
        self.assertTrue(reply["success"], reply)
        a, segment = reply["canvas"]["add"]
        b = segment["point_ids"]["B"]
        self.assertEqual(reply["point_modes"][a["id"]], "fixed")
        self.move(b, [12, 16])
        pos = self.manager.get_state("drag")["geometry_registry"]["points"][b]["coordinates"]
        self.assertAlmostEqual(pos[0], 2.4)
        self.assertAlmostEqual(pos[1], 3.2)

    def test_explicit_length_can_reuse_the_named_anchor_on_existing_canvas(self):
        from controller import xuly_chatbot

        created = self.run_commands(self.point("a", [0, 0]), self.point("b", [4, 0]),
                                    dict(tool="create_square", points=["@a", "@b"], label="ABCD"))
        a, b, square = created["canvas"]["add"]
        with patch.object(xuly_chatbot, "state_manager", self.manager):
            reply = xuly_chatbot.xuly_thongtin(
                "Vẽ đoạn thẳng AB có độ dài bằng 5, cố định điểm A tại (0,0), cho B tại (5,0).", "drag",
            )
            edited = xuly_chatbot.xuly_thongtin(
                "Sửa lại vị trí A và B sao cho đoạn thẳng AB có độ dài đúng = 6.", "drag",
            )
        self.assertTrue(reply["success"], reply)
        self.assertTrue(edited["success"], edited)
        segment, = reply["canvas"]["add"]
        self.assertEqual(segment["point_ids"]["A"], a["id"])
        self.assertEqual(reply["point_modes"][a["id"]], "fixed")
        self.assertEqual(edited["canvas"]["update"][0]["points"], [[0, 0], [6, 0]])
        self.assertEqual(self.manager.get_object("drag", b["id"])["position"], [4, 0])
        self.assertEqual(self.manager.get_object("drag", square["id"])["coordinates"], square["coordinates"])
        self.move(square["point_ids"]["D"], [-1, 4])
        self.assertEqual(self.manager.get_object("drag", square["id"])["coordinates"]["D"], [-1, 4])
        self.assertEqual(self.manager.get_object("drag", segment["id"])["points"], [[0, 0], [6, 0]])

    def test_chat_builds_two_intersecting_lines_and_updates_intersection(self):
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần planner"),
        ):
            reply = xuly_chatbot.xuly_thongtin(
                "Vẽ hai đường thẳng AB và CD cắt nhau tại I, với A(0,0), B(4,4), C(0,4), D(4,0).", "drag",
            )
        self.assertTrue(reply["success"], reply)
        by_label = {obj["label"]: obj for obj in reply["canvas"]["add"]}
        self.assertEqual(by_label["I"]["position"], [2, 2])
        self.assertEqual(by_label["AB"]["extent"], "infinite")
        self.assertEqual(by_label["CD"]["extent"], "infinite")
        response = self.move(by_label["B"]["id"], [4, 2])
        moved = {obj["id"]: obj for obj in response["canvas"]["update"]}
        point = moved[by_label["I"]["id"]]["position"]
        self.assertAlmostEqual(point[0], 8 / 3)
        self.assertAlmostEqual(point[1], 4 / 3)

    def test_chat_cube_draws_space_diagonals_and_translates_rigidly(self):
        from math import dist, sqrt
        from controller import xuly_chatbot

        with patch.object(xuly_chatbot, "state_manager", self.manager), patch.object(
            xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("Không cần planner"),
        ):
            reply = xuly_chatbot.xuly_thongtin(
                "Dựng hình lập phương ABCD.A'B'C'D' cạnh 4. Vẽ hai đường chéo không gian.", "drag",
            )
        self.assertTrue(reply["success"], reply)
        anchor, cube, first, second = reply["canvas"]["add"]
        self.assertEqual(set(cube["vertices"]), {"A", "B", "C", "D", "A'", "B'", "C'", "D'"})
        self.assertEqual(cube["height"], 4)
        self.assertEqual(first["point_ids"], {"A": anchor["id"], "C'": cube["point_ids"]["C'"]})
        self.assertEqual(second["point_ids"], {"B": cube["point_ids"]["B"], "D'": cube["point_ids"]["D'"]})
        delta = [2, -1, 3]
        tip = cube["vertices"]["C'"]
        moved = self.move(cube["point_ids"]["C'"], [x + shift for x, shift in zip(tip, delta)])
        updated = {obj["id"]: obj for obj in moved["canvas"]["update"]}
        for name, xyz in cube["vertices"].items():
            self.assertEqual(updated[cube["id"]]["vertices"][name], [x + shift for x, shift in zip(xyz, delta)])
        for diagonal in (first, second):
            self.assertAlmostEqual(dist(*updated[diagonal["id"]]["points"]), 4 * sqrt(3))

    def test_dragging_legacy_cube_preserves_all_edge_vectors(self):
        vertices = dict(zip(("A", "B", "C", "D", "A'", "B'", "C'", "D'"), (
            [0, 0, 0], [3, 0, 0], [3, 3, 0], [0, 3, 0],
            [0, 0, 3], [3, 0, 3], [3, 3, 3], [0, 3, 3],
        )))
        self.manager.add_object("drag", {
            "id": "legacy-cube", "kind": "cube", "dimension": "3d", "label": "Lập phương",
            "vertices": vertices,
        })
        refs = self.manager.get_state("drag")["geometry_registry"]["objects"]["legacy-cube"]["point_ids"]
        self.move(refs["C'"], [4, 5, 9])
        result = self.manager.get_object("drag", "legacy-cube")
        for name, xyz in vertices.items():
            self.assertEqual(result["vertices"][name], [xyz[0] + 1, xyz[1] + 2, xyz[2] + 6])
