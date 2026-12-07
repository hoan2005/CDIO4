import math
import unittest
from unittest.mock import patch
from uuid import uuid4

from controller import xuly_chatbot
from orchestrator.llm_client import LLMClient
from orchestrator.orchestrator import Orchestrator, PlanValidationError, validate_plan
from test_chat_response_strategy import review_result


class PlanningSkillTests(unittest.TestCase):
    def setUp(self):
        self.client = LLMClient(api_key="test-gemini")
        self.client.groq_key = "test-groq"
        self.conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, self.conversation_id)

    def test_mixed_geometry_selects_three_modules_retries_and_draws(self):
        cube = {"id": "cube", "domain": "geometry", "operation": "draw_cube", "input": {
            "side_length": 5, "vertices": ["I", "J", "K", "L", "I1", "J1", "K1", "L1"],
        }}
        pyramid_input = {
            "vertices": ["S", "A", "B", "C"], "base_order": ["A", "B", "C"], "apex_name": "S",
            "coordinates": {"A": [0, 0, 0], "B": [4, 0, 0], "C": [0, 3, 0], "S": [1, 1, 4]},
        }
        pyramid = {"id": "pyramid", "domain": "geometry", "operation": "draw_pyramid", "input": pyramid_input}
        bad_pyramid = {**pyramid, "input": {**pyramid_input, "coordinates": {"S": [1, 1, 4]}}}
        projection = {"id": "projection", "domain": "geometry", "operation": "draw_point",
                      "depends_on": ["pyramid"], "input": {
                          "name": "H", "constructions": {"H": {
                              "construct": "plane_perpendicular_foot",
                              "depends_on": ["S", "A", "B", "C"], "params": {},
                          }},
                      }}
        results = [
            {"skills": ["cube", "pyramid", "projection", "cube"]},
            {"tasks": [cube, bad_pyramid, projection]},
            {"tasks": [cube, pyramid, projection]},
            {"content": "Đã vẽ hình và hình chiếu.", "checks": []},
            review_result(figure_consistency="passed"),
        ]
        with (
            patch.object(xuly_chatbot, "llm_client", self.client),
            patch.object(self.client, "request_once", side_effect=results) as calls,
            patch("builtins.print"),
        ):
            response = xuly_chatbot.xuly_thongtin(
                "Vẽ hình lập phương cạnh 5 và hình chóp S.ABC, dựng hình chiếu H của S lên đáy.",
                self.conversation_id,
            )
        self.assertTrue(response["success"], response["message"]["content"])
        self.assertEqual([call.kwargs["stage"] for call in calls.call_args_list],
                         ["classify", "plan", "plan", "explain", "answer_review"])
        self.assertEqual(calls.call_args_list[0].args[0], self.client.routes["classify"][0])
        planner = calls.call_args_list[1].args[1]
        for title in ("Hình lập phương (cube)", "Hình chóp (pyramid)", "Hình chiếu vuông góc (projection)"):
            self.assertEqual(planner.count(title), 1)
        self.assertNotIn("Đồ thị và miền phẳng", planner)
        self.assertIn("Thiếu tọa độ hoặc phép dựng cho các đỉnh A, B, C",
                      calls.call_args_list[2].args[2])
        drawn = {obj["kind"]: obj for obj in response["canvas"]["add"]}
        self.assertEqual(set(drawn), {"cube", "pyramid", "point"})
        self.assertEqual(drawn["point"]["position"], [1.0, 1.0, 0.0])

    def test_invalid_classifier_selection_uses_local_matching(self):
        plan = {"tasks": [{"operation": "draw_cube", "input": {"side_length": 5}}]}
        with patch.object(self.client, "request_once", side_effect=[{"skills": ["../prompt"]}, {"skills": ["../prompt"]}, plan]) as calls:
            result = Orchestrator(self.client).create_plan("Vẽ hình lập phương màu xanh, cạnh 5.")
        self.assertIn("Hình lập phương (cube)", calls.call_args.args[1])
        self.assertNotIn("Hình chóp (pyramid)", calls.call_args.args[1])
        self.assertEqual(result["tasks"][0]["input"]["side_length"], 5)

    def test_extrema_skills_guide_the_plan_and_mark_the_graph(self):
        plot = {"id": "plot", "domain": "calculus", "operation": "draw_function", "input": {
            "expression": "x^3-3*x", "x_range": [-3, 3], "show_extrema": True,
        }}
        plan = {"needs_symbolic_compute": False, "tasks": [plot]}
        with (
            patch.object(xuly_chatbot, "llm_client", self.client),
            patch.object(self.client, "request_once", side_effect=[
                {"skills": ["unknown"]}, {"skills": ["unknown"]}, plan,
                {"content": "Đã vẽ đồ thị.", "checks": []}, review_result(figure_consistency="passed"),
            ]) as calls,
            patch("builtins.print"),
        ):
            response = xuly_chatbot.xuly_thongtin(
                "Vẽ đồ thị y=x^3-3*x và đánh dấu các điểm cực đại, cực tiểu.",
                self.conversation_id,
            )
        self.assertTrue(response["success"], response["message"]["content"])
        planner_prompt = calls.call_args_list[2].args[1]
        self.assertIn("Đồ thị và miền phẳng (graphs)", planner_prompt)
        self.assertIn("Giải tích THPT", planner_prompt)
        self.assertIn("input.show_extrema=true", planner_prompt)
        graph, = response["canvas"]["add"]
        self.assertEqual({marker["label"]: marker["position"] for marker in graph["markers"]}, {
            "Cực đại": [-1, 2], "Cực tiểu": [1, -2],
        })

    def test_circle_tangent_draws_an_infinite_line_without_a_visible_second_point(self):
        question = "Vẽ đường tròn tâm O, lấy A trên đường tròn, vẽ OA và tiếp tuyến tại A. Nêu quan hệ."
        canonical = {"name": "d", "through": "A", "perpendicular_to": ["O", "A"],
                     "extent": "infinite", "mark_right_angle": True}
        legacy = {"points": ["A", "B"], "extent": "infinite", "mark_right_angle": True, "constraints": [
            {"type": "perpendicular_lines", "line_1": ["O", "A"], "line_2": ["A", "B"]},
        ]}
        named_legacy = {**legacy, "name": "d", "constraints": [
            {"type": "perpendicular_lines", "line_1": "OA", "line_2": "d"},
        ]}
        for line_input, point_fields, early_constraints in (
            (canonical, {"constructions": {"A": {
                "construct": "circle_boundary", "depends_on": ["circle"],
                "params": {"angle_degrees": math.degrees(math.atan2(4, 3))},
            }}}, [{"type": "perpendicular_lines", "line_1": "OA", "line_2": ["A", "d"]}]),
            (legacy, {"coordinates": {"A": [4, 6]}}, []),
            (named_legacy, {"coordinates": {"A": [4, 6]}}, []),
        ):
            with self.subTest(line_input=line_input, point_fields=point_fields):
                conversation = str(uuid4())
                self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation)
                plan = {"problem_type": "geometry", "domains": ["plane_geometry"], "visual_dimension": "2d", "tasks": [
                    {"id": "o", "operation": "draw_point", "input": {
                        "name": "O", "coordinates": {"O": [1, 2]}, "constraints": early_constraints,
                    }},
                    {"id": "circle", "operation": "draw_circle", "depends_on": ["o"], "input": {
                        "center": "O", "radius": 5,
                        "constraints": [{"type": "circle_radius", "center": "O", "radius": 5}],
                    }},
                    {"id": "a", "operation": "draw_point", "depends_on": ["circle"], "input": {
                        "name": "A", **point_fields,
                        "constraints": [{"type": "point_on_circle", "point": "A", "circle": "O"}],
                    }},
                    {"id": "radius", "operation": "draw_line", "depends_on": ["o", "a"],
                     "input": {"name": "OA", "points": ["O", "A"], "extent": "segment"}},
                    {"id": "tangent", "operation": "draw_line", "depends_on": ["a"], "input": line_input},
                    {"id": "answer", "operation": "answer", "input": {"question": "Nêu quan hệ"}},
                ]}
                for task in plan["tasks"]:
                    task["domain"] = "plane_geometry"
                with (
                    patch.object(xuly_chatbot, "llm_client", self.client),
                    patch.object(self.client, "request_once", side_effect=[
                        {"skills": ["plane_geometry"]}, plan,
                        {"content": "OA vuông góc với d tại A.", "checks": []}, review_result(final_formula="passed", figure_consistency="passed"),
                    ]) as calls,
                    patch("builtins.print"),
                ):
                    response = xuly_chatbot.xuly_thongtin(question, conversation)
                self.assertTrue(response["success"], response["message"]["content"])
                objects = response["canvas"]["add"]
                self.assertEqual({obj["label"] for obj in objects if obj["kind"] == "point"}, {"O", "A"})
                lines = {obj["label"]: obj for obj in objects if obj["kind"] == "line"}
                self.assertEqual(lines["OA"]["extent"], "segment")
                self.assertEqual(lines["d"]["extent"], "infinite")
                start, end = lines["d"]["points"]
                self.assertAlmostEqual(start[0], 4)
                self.assertAlmostEqual(start[1], 6)
                self.assertAlmostEqual(3 * (end[0] - start[0]) + 4 * (end[1] - start[1]), 0)
                angle, = [obj for obj in objects if obj["kind"] == "angle"]
                self.assertTrue(angle["right_angle"])
                self.assertEqual(angle["points"][1], "A")
                self.assertEqual(angle["label"], "Góc vuông tại A")
                self.assertAlmostEqual(angle["angle_degrees"], 90)
                self.assertIn("OA vuông góc với d", response["message"]["content"])
                self.assertIn("Trong từng task answer, giữ đúng yêu cầu", calls.call_args_list[1].args[1])
                answer_prompt = calls.call_args_list[2].args[1]
                self.assertIn("Nêu tính chất hoặc quan hệ", answer_prompt)
                self.assertIn("Không dùng chính mệnh đề cần chứng minh", answer_prompt)
                self.assertIn('"right_angle": true', calls.call_args_list[2].args[2])

    def test_skill_ids_are_normalized_to_execution_domains(self):
        plan = validate_plan({
            "problem_type": "plane_geometry",
            "domains": ["plane_geometry", "geometry", "graphs", "counting_probability"],
            "tasks": [
                {"operation": "draw_circle", "domain": "plane_geometry"},
                {"operation": "draw_function", "domain": "graphs"},
                {"operation": "answer", "domain": "counting_probability"},
            ],
        })
        self.assertEqual(plan["problem_type"], "geometry")
        self.assertEqual(plan["domains"], ["geometry", "calculus", "probability"])
        self.assertEqual([task["domain"] for task in plan["tasks"]], ["geometry", "calculus", "probability"])

    def test_unsupported_drawing_domain_is_rejected_during_planning(self):
        with self.assertRaisesRegex(PlanValidationError, "domain chưa được hỗ trợ"):
            validate_plan({"tasks": [{"operation": "draw_circle", "domain": "unregistered"}]})

    def test_line_constraints_can_reference_named_canvas_lines(self):
        state_lines = {"line_1": {"kind": "line", "label": "d", "point_names": ["C", "D"]}}
        plan = validate_plan({"tasks": [{"operation": "draw_line", "input": {
            "points": ["A", "B"], "extent": "infinite",
            "constraints": [{"type": "parallel_lines", "line_1": ["A", "B"], "line_2": ["d"]}],
        }}]}, point_names={"A", "B", "C", "D"}, canvas_objects=state_lines)
        constraint, = plan["tasks"][0]["input"]["constraints"]
        self.assertEqual(constraint["line_2"], ["C", "D"])

    def test_segment_requires_both_endpoints(self):
        with self.assertRaisesRegex(PlanValidationError, "Đoạn thẳng thiếu tọa độ hoặc phép dựng cho B"):
            validate_plan({"visual_dimension": "2d", "tasks": [{
                "operation": "draw_line", "input": {
                    "points": ["A", "B"], "coordinates": {"A": [0, 0]}, "extent": "segment",
                },
            }]})

    def test_draw_cube_without_dimensions_survives_repeated_clarify_plans(self):
        clarify = {"ambiguous": True, "tasks": [{"operation": "clarify"}]}
        with patch.object(self.client, "request_once", side_effect=[{"skills": []}] + [clarify] * 5) as calls:
            plan = Orchestrator(self.client).create_plan("Vẽ hình lập phương")
        self.assertIn("Hình lập phương (cube)", calls.call_args.args[1])
        self.assertFalse(plan["ambiguous"])
        vertices = plan["tasks"][0]["input"]["coordinates"]
        self.assertEqual(len(vertices), 8)
        self.assertEqual(math.dist(vertices["A"], vertices["B"]), 1)

    def test_validator_rejects_dependency_cycle(self):
        with self.assertRaisesRegex(PlanValidationError, "phụ thuộc theo vòng"):
            validate_plan({"tasks": [
                {"id": "draw", "operation": "draw_line", "depends_on": ["point"]},
                {"id": "point", "operation": "draw_point", "input": {"name": "A"}, "depends_on": ["draw"]},
            ]})
