import json
import math
import re
import unittest
from uuid import uuid4
from unittest.mock import Mock, patch

from controller import xuly_chatbot
from controller.xuly_chatbot import _collect_state_points, _is_canvas_delete_request
from controller.execution_controller import ExecutionController
from geometry_validator.geometry_model import recompute_dependents
from math_engine.draw.draw_2D_3D import draw_angle, draw_equal_segments, draw_line
from math_engine.draw.draw_3D import draw_polygon_3d
from orchestrator.orchestrator import (
    ALLOWED_OPERATIONS,
    Orchestrator,
    PlanValidationError,
    ensure_answer_task,
    validate_plan,
)
from orchestrator.prompt import ORCHESTRATOR_SYSTEM_PROMPT
from controller.final_answer_prompt import FINAL_ANSWER_SYSTEM_PROMPT
from state.state_manager import StateManager
from test_chat_response_strategy import review_result


PYRAMID_QUIZ = (
    "Cho hình chóp S.ABCD có đáy ABCD là hình chữ nhật và SA⊥(ABCD). "
    "Mặt phẳng nào sau đây vuông góc với mặt phẳng (ABCD)?A.(SAB).B.(SBC).C.(SCD).D.(SBD)."
)
PYRAMID_ANSWER = "Chọn A. Vì (SAB) chứa SA và SA vuông góc với (ABCD)."


class CanvasPlanningFeatureTests(unittest.TestCase):
    def test_projects_onto_plane_named_in_same_plan_and_recomputes_after_point_moves(self):
        question = "Vẽ mặt phẳng (P), hình chiếu H của M lên (P), rồi nối MH."
        plan = {"visual_dimension": "3d", "tasks": [
            {"id": "plane", "operation": "draw_plane", "input": {"name": "P", "coefficients": [1, 0, 1, -1]}},
            {"id": "point", "operation": "draw_point", "input": {"name": "M", "coordinates": {"M": [2, 3, 5]}}},
            {"id": "foot", "operation": "draw_point", "depends_on": ["plane", "point"], "input": {
                "name": "H", "coordinates": {"H": [2, 3, 0]},
                "constructions": {"H": {"construct": "plane_perpendicular_foot", "depends_on": ["M"],
                                         "params": {"plane": "(P)"}}},
            }},
            {"id": "line", "operation": "draw_line", "depends_on": ["foot"], "input": {"points": ["M", "H"]}},
        ]}
        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        with (
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["projection"]}, plan, {"content": "Đã dựng H và nối MH.", "checks": []},
                review_result(figure_consistency="passed"),
            ]),
            patch("builtins.print"),
        ):
            response = xuly_chatbot.xuly_thongtin(question, conversation_id)
        self.assertTrue(response["success"], response["message"]["content"])
        objects = xuly_chatbot.state_manager.get_state(conversation_id)["canvas_objects"]
        foot = next(obj for obj in objects.values() if obj["label"] == "H")
        for actual, expected in zip(foot["position"], [-1, 3, 2]):
            self.assertAlmostEqual(actual, expected)
        _, recomputed = recompute_dependents(objects, {"M": [2, 3, 7]})
        for actual, expected in zip(recomputed["H"], [-2, 3, 3]):
            self.assertAlmostEqual(actual, expected)

    def test_quiz_keeps_full_question_alongside_a_valid_drawing(self):
        question = (
            "Câu 1. Nguyên hàm của e^x là: A. x B. e^x+C C. 0 D. 1.\n"
            "Câu 2. Theo hình vẽ bên, chọn thể tích đúng: A. công thức 1 B. công thức 2 C. công thức 3 D. công thức 4.\n"
            "Câu 3. Hai mẫu có tần số 3,4,8,6,4 và 6,8,16,12,8. Tính và so sánh độ lệch chuẩn. "
            "A. s1=s2 B. s1=2s2 C. 2s1=s2 D. 4s1=s2."
        )
        proposal = {"problem_type": "statistics", "needs_visual": True, "needs_symbolic_compute": True, "tasks": [
            {"id": "chart", "operation": "draw_histogram", "input": {"groups": [[8, 10, 3]]}},
            {"id": "solve", "operation": "answer", "depends_on": ["chart"], "input": {"question": "Tính trung vị."}},
        ]}
        with patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[
            {"skills": ["statistics", "calculus"]}, proposal,
        ]):
            plan = Orchestrator(xuly_chatbot.llm_client).create_plan(question)
        self.assertTrue(plan["needs_visual"])
        self.assertEqual([task["operation"] for task in plan["tasks"]], ["draw_histogram", "answer"])
        self.assertEqual(plan["tasks"][-1]["input"], {"question": question})
        with patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[
            {"skills": ["statistics"]},
            {**proposal, "tasks": [proposal["tasks"][0]]},
        ]):
            plan = Orchestrator(xuly_chatbot.llm_client).create_plan(question + "\nVẽ thêm biểu đồ histogram cho Câu 3.")
        self.assertIn("draw_histogram", [task["operation"] for task in plan["tasks"]])

    def test_pyramid_multiple_choice_answers_when_drawing_plan_is_invalid(self):
        question = PYRAMID_QUIZ + "\nHãy vẽ hình minh họa."
        invalid_plan = {"ambiguous": True, "needs_visual": True, "tasks": [
            {"id": "task_6", "operation": "draw_pyramid", "input": {"base_order": ["A", "B", "C", "D"]}},
        ]}
        with self.assertRaisesRegex(PlanValidationError, "task_6: vertices phải là list không rỗng"):
            validate_plan(invalid_plan)

        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        with (
            patch.object(xuly_chatbot.llm_client, "request_once", side_effect=[
                {"skills": ["pyramid"]}, invalid_plan,
                {"content": PYRAMID_ANSWER, "checks": []},
                review_result(final_formula="passed"),
            ]) as calls,
            patch("builtins.print"),
        ):
            response = xuly_chatbot.xuly_thongtin(question, conversation_id)

        self.assertTrue(response["success"], response["message"]["content"])
        self.assertIn("Chọn A", response["message"]["content"])
        self.assertEqual(response["canvas"]["add"], [])
        self.assertEqual([call.kwargs["stage"] for call in calls.call_args_list],
                         ["classify", "plan", "math", "answer_review"])
        payload = json.loads(calls.call_args_list[2].args[2].rsplit("\n", 1)[1])
        self.assertEqual(payload["answer_questions"], [question])

    def test_multiple_choice_answers_when_geometry_validation_fails(self):
        invalid_geometry = {"tasks": [{
            "operation": "draw_point", "input": {"name": "S", "coordinates": {"S": [0, 2, 3, 4]}},
        }]}
        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        with (
            patch.object(xuly_chatbot.llm_client, "request_once", side_effect=[
                {"skills": ["pyramid"]}, invalid_geometry,
                {"content": PYRAMID_ANSWER, "checks": []}, review_result(final_formula="passed"),
            ]) as calls,
            patch.object(xuly_chatbot.execution_controller, "run") as draw,
            patch("builtins.print"),
        ):
            response = xuly_chatbot.xuly_thongtin(PYRAMID_QUIZ, conversation_id)

        draw.assert_not_called()
        self.assertTrue(response["success"])
        self.assertEqual(response["message"]["content"], PYRAMID_ANSWER)
        self.assertEqual(response["canvas"]["add"], [])
        self.assertEqual(calls.call_args_list[2].kwargs["stage"], "math")

    def test_pyramid_multiple_choice_draws_and_answers_when_valid(self):
        task = {"operation": "draw_pyramid", "input": {
            "vertices": ["S", "A", "B", "C", "D"],
            "base_order": ["A", "B", "C", "D"],
            "coordinates": {"A": [0, 0, 0], "B": [3, 0, 0], "C": [3, 2, 0], "D": [0, 2, 0], "S": [0, 0, 2]},
        }}
        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        with (
            patch.object(xuly_chatbot.llm_client, "request_once", side_effect=[
                {"skills": ["pyramid"]}, {"visual_dimension": "3d", "tasks": [task]},
                {"content": PYRAMID_ANSWER, "checks": []}, review_result(final_formula="passed"),
            ]) as calls,
            patch("builtins.print"),
        ):
            response = xuly_chatbot.xuly_thongtin(PYRAMID_QUIZ, conversation_id)

        self.assertTrue(response["success"])
        self.assertEqual(response["message"]["content"], PYRAMID_ANSWER)
        pyramid, = response["canvas"]["add"]
        self.assertEqual(pyramid["kind"], "pyramid")
        self.assertIn(pyramid["id"], xuly_chatbot.state_manager.get_state(conversation_id)["canvas_objects"])
        self.assertEqual(calls.call_args_list[2].kwargs["stage"], "explain")

    def test_multiple_choice_discards_partial_drawing_when_execution_fails(self):
        tasks = [
            {"operation": "draw_point", "input": {"name": "S", "coordinates": {"S": [0, 0, 2]}}},
            {"operation": "draw_plane", "input": {"coefficients": [0, 0, 1, 0]}},
        ]
        for question in (PYRAMID_QUIZ, "Vẽ điểm S và mặt phẳng đáy (ABCD)."):
            with self.subTest(question=question):
                conversation_id = str(uuid4())
                self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
                existing = {"id": "point_T", "kind": "point", "label": "T", "position": [1, 2, 3]}
                xuly_chatbot.state_manager.add_object(conversation_id, existing)
                with (
                    patch.object(xuly_chatbot.llm_client, "request_once", side_effect=[
                        {"skills": ["pyramid"]}, {"visual_dimension": "3d", "tasks": tasks},
                        {"content": PYRAMID_ANSWER, "checks": []}, review_result(final_formula="passed"),
                    ]) as calls,
                    patch.dict(xuly_chatbot.execution_controller.drawing_handlers, {
                        "draw_plane": Mock(side_effect=ValueError("Không thể dựng mặt phẳng")),
                    }),
                    patch("builtins.print"),
                ):
                    response = xuly_chatbot.xuly_thongtin(question, conversation_id)

                if question == PYRAMID_QUIZ:
                    self.assertTrue(response["success"])
                    self.assertEqual(response["message"]["content"], PYRAMID_ANSWER)
                    self.assertEqual(response["canvas"]["add"], [])
                    objects = xuly_chatbot.state_manager.get_state(conversation_id)["canvas_objects"]
                    self.assertEqual(objects, {"point_T": existing})
                    self.assertEqual(calls.call_args_list[2].kwargs["stage"], "math")
                else:
                    self.assertFalse(response["success"])
                    self.assertIn("Không thể dựng mặt phẳng", response["errors"])
                    self.assertEqual(calls.call_count, 2)

    def test_draw_line_distinguishes_infinite_lines_from_segments(self):
        line_input = {
            "points": ["A", "B"],
            "coordinates": {"A": [0, 0], "B": [3, 4]},
        }
        segment = draw_line(line_input)
        infinite_line = draw_line({**line_input, "extent": "infinite"})

        self.assertEqual(segment["extent"], "segment")
        self.assertEqual(infinite_line["extent"], "infinite")
        with self.assertRaisesRegex(ValueError, "extent phải là"):
            draw_line({**line_input, "extent": "ray"})

    def test_chat_draws_cube_with_side_five_and_no_vertices_in_plan(self):
        question = "vẽ hình lập phương cạnh =5"
        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        for data in ({"side_length": 5}, {}, {"side_length": 4}):
            with self.subTest(data=data):
                plan = {"needs_symbolic_compute": False, "tasks": [
                    {"id": "cube", "domain": "geometry", "operation": "draw_cube", "input": data},
                ]}
                with (
                    patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[
                        {"skills": ["cube"]}, plan, {"content": "Đã vẽ hình.", "checks": []},
                        review_result(figure_consistency="passed"),
                    ]),
                    patch("builtins.print"),
                ):
                    response = xuly_chatbot.xuly_thongtin(question, conversation_id)
                self.assertTrue(response["success"], response["message"]["content"])
                cube, = response["canvas"]["add"]
                self.assertEqual(cube["kind"], "cube")
                self.assertEqual(cube["dimension"], "3d")
                points = list(cube["vertices"].values())
                self.assertEqual(len(points), 8)
                for i in range(4):
                    j = (i + 1) % 4
                    for start, end in ((i, j), (i + 4, j + 4), (i, i + 4)):
                        self.assertEqual(math.dist(points[start], points[end]), 5)
        self.assertNotIn("A", cube["vertices"])

    def test_cube_plan_preserves_legacy_coordinates_without_vertex_list(self):
        names = ["A", "B", "C", "D", "A1", "B1", "C1", "D1"]
        coordinates = dict(zip(names, [
            [10, 10, 10], [15, 10, 10], [15, 15, 10], [10, 15, 10],
            [10, 10, 15], [15, 10, 15], [15, 15, 15], [10, 15, 15],
        ]))
        plan = {"tasks": [{"operation": "draw_cube", "input": {"coordinates": coordinates}}]}
        normalized = validate_plan(plan)["tasks"][0]["input"]
        self.assertEqual(normalized["vertices"], names)
        self.assertEqual(normalized["coordinates"], coordinates)

    def test_cube_plan_rejects_invalid_side_before_execution(self):
        for side in (0, -5, True, "NaN"):
            with self.subTest(side=side), self.assertRaisesRegex(PlanValidationError, "Độ dài cạnh"):
                validate_plan({"tasks": [{"operation": "draw_cube", "input": {"side_length": side}}]})

    def test_3d_polygon_is_validated_and_keeps_vertex_order(self):
        polygon = draw_polygon_3d({
            "vertices": ["A", "B", "C"],
            "coordinates": {
                "A": [42, 0, 0],
                "B": [0, 21, 0],
                "C": [0, 0, 10.5],
            },
        })
        self.assertEqual(polygon["kind"], "polygon")
        self.assertEqual(polygon["dimension"], "3d")
        self.assertEqual(polygon["vertex_order"], ["A", "B", "C"])
        self.assertEqual(len(polygon["edges"]), 3)

    def test_3d_polygon_rejects_non_coplanar_vertices(self):
        with self.assertRaisesRegex(ValueError, "đồng phẳng"):
            draw_polygon_3d({
                "vertices": ["A", "B", "C", "D"],
                "coordinates": {
                    "A": [0, 0, 0],
                    "B": [1, 0, 0],
                    "C": [0, 1, 0],
                    "D": [0, 0, 1],
                },
            })

    def test_3d_polygon_points_are_available_to_follow_up_tasks(self):
        polygon = draw_polygon_3d({
            "vertices": ["A", "B", "C"],
            "coordinates": {
                "A": [1, 0, 0],
                "B": [0, 1, 0],
                "C": [0, 0, 1],
            },
        })
        points = _collect_state_points({
            "canvas_objects": {polygon["id"]: polygon},
        })
        self.assertEqual(points["A"], [1, 0, 0])
        self.assertEqual(points["B"], [0, 1, 0])
        self.assertEqual(points["C"], [0, 0, 1])

    def test_angle_and_equal_segment_markers_require_valid_geometry(self):
        angle = draw_angle({
            "points": ["B", "A", "C"],
            "coordinates": {"A": [0, 0], "B": [3, 0], "C": [0, 4]},
            "right_angle": True,
        })
        self.assertTrue(angle["right_angle"])
        self.assertAlmostEqual(angle["angle_degrees"], 90)

        with self.assertRaisesRegex(ValueError, "không tạo góc 90"):
            draw_angle({
                "points": ["B", "A", "C"],
                "coordinates": {"A": [0, 0], "B": [3, 0], "C": [1, 4]},
                "right_angle": True,
            })

        marks = draw_equal_segments({
            "segments": [["A", "B"], ["C", "D"]],
            "coordinates": {
                "A": [0, 0], "B": [3, 0], "C": [0, 2], "D": [3, 2],
            },
            "mark_count": 2,
        })
        self.assertEqual(marks["mark_count"], 2)
        with self.assertRaisesRegex(ValueError, "không có cùng độ dài"):
            draw_equal_segments({
                "segments": [["A", "B"], ["C", "D"]],
                "coordinates": {
                    "A": [0, 0], "B": [3, 0], "C": [0, 2], "D": [4, 2],
                },
            })

    def test_3d_perpendicular_to_plane_has_two_valid_right_angle_markers(self):
        coordinates = {
            "A": [0, 0, 0],
            "B": [3, 0, 0],
            "C": [0, 4, 0],
            "S": [0, 0, 5],
        }
        for points in (["S", "A", "B"], ["S", "A", "C"]):
            angle = draw_angle({
                "points": points,
                "coordinates": coordinates,
                "right_angle": True,
            })
            self.assertEqual(angle["dimension"], "3d")
            self.assertTrue(angle["right_angle"])
            self.assertAlmostEqual(angle["angle_degrees"], 90)

    def test_prompt_selects_3d_for_xyz_and_marks_line_plane_perpendicularity(self):
        self.assertIn("bắt buộc dùng operation 3D phù hợp", ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn('["S","A","B"]', ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn('["S","A","C"]', ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn("right_angle=true", ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn('extent="infinite"', ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn('extent="segment"', ORCHESTRATOR_SYSTEM_PROMPT)

    def test_new_draw_tasks_execute_and_update_canvas_state(self):
        manager = StateManager()
        state = manager.get_state("draw_markers_test")
        plan = {
            "tasks": [
                {
                    "id": "face",
                    "domain": "geometry",
                    "operation": "draw_polygon_3d",
                    "input": {
                        "vertices": ["A", "B", "C"],
                        "coordinates": {
                            "A": [0, 0, 0],
                            "B": [3, 0, 0],
                            "C": [0, 4, 0],
                        },
                    },
                },
                {
                    "id": "right-angle",
                    "domain": "geometry",
                    "operation": "draw_angle",
                    "input": {
                        "points": ["B", "A", "C"],
                        "coordinates": {
                            "A": [0, 0, 0],
                            "B": [3, 0, 0],
                            "C": [0, 4, 0],
                        },
                        "right_angle": True,
                    },
                },
                {
                    "id": "equal-edges",
                    "domain": "geometry",
                    "operation": "draw_equal_segments",
                    "input": {
                        "segments": [["A", "B"], ["C", "D"]],
                        "coordinates": {
                            "A": [0, 0, 0],
                            "B": [3, 0, 0],
                            "C": [0, 1, 0],
                            "D": [3, 1, 0],
                        },
                    },
                },
            ],
        }
        result = ExecutionController(manager).run(plan, state)
        self.assertTrue(result["success"], result)
        self.assertEqual(
            [obj["kind"] for obj in result["canvas"]["add"]],
            ["polygon", "angle", "equal_segments"],
        )
        self.assertEqual(len(manager.get_state("draw_markers_test")["canvas_objects"]), 3)

    def test_planner_contract_includes_answer_and_geometry_operations(self):
        self.assertTrue({
            "answer", "draw_polygon_3d", "draw_angle", "draw_equal_segments",
        }.issubset(ALLOWED_OPERATIONS))
        plan = validate_plan({
            "problem_type": "geometry",
            "tasks": [
                {"id": "answer", "domain": "other", "operation": "answer"},
                {"id": "draw", "domain": "geometry", "operation": "draw_polygon_3d"},
            ],
        })
        self.assertEqual([task["operation"] for task in plan["tasks"]], ["answer", "draw_polygon_3d"])
        self.assertIn('"operation": "answer"', ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn('"operation": "draw_polygon_3d"', ORCHESTRATOR_SYSTEM_PROMPT)
        used_operations = re.findall(
            r'"operation"\s*:\s*"([^"]+)"',
            ORCHESTRATOR_SYSTEM_PROMPT,
        )
        self.assertTrue(set(used_operations).issubset(ALLOWED_OPERATIONS))

    def test_planner_adds_missing_answer_task_to_mixed_request(self):
        incomplete_plan = {
            "tasks": [
                {"id": "draw", "domain": "geometry", "operation": "draw_polygon_3d"},
            ],
        }
        completed = ensure_answer_task(
            incomplete_plan,
            "Tính T và vẽ tam giác mặt phẳng trong không gian.",
        )
        self.assertEqual(
            [task["operation"] for task in completed["tasks"]],
            ["draw_polygon_3d", "answer"],
        )
        self.assertEqual(len(incomplete_plan["tasks"]), 1)
        self.assertTrue(completed["needs_symbolic_compute"])

        class FakeLLM:
            def generate_json(self, **_kwargs):
                return incomplete_plan

        generated = Orchestrator(FakeLLM()).create_plan(
            "Tính T và vẽ tam giác mặt phẳng trong không gian."
        )
        self.assertEqual(generated["tasks"][-1]["operation"], "answer")

    def test_intercept_plane_few_shot_coordinates_satisfy_the_given_data(self):
        a, b, c = 42.0, 21.0, 10.5
        x, y, z = 2.0, 4.0, 8.0
        self.assertAlmostEqual(a, 2 * b)
        self.assertAlmostEqual(a, 4 * c)
        self.assertAlmostEqual(b * c * x + a * c * y + a * b * z, a * b * c)
        self.assertAlmostEqual(a + b + c, 73.5)

    def test_probability_prompt_covers_dependent_draws_and_checks(self):
        self.assertIn("không hoàn lại", FINAL_ANSWER_SYSTEM_PROMPT)
        self.assertIn("chưa chứng minh độc lập", FINAL_ANSWER_SYSTEM_PROMPT)
        self.assertIn(r"\frac{3}{5}", FINAL_ANSWER_SYSTEM_PROMPT)

    def test_empty_canvas_delete_intent_is_distinguished_from_math(self):
        self.assertTrue(_is_canvas_delete_request("hãy xóa đối tượng trên canvas"))
        self.assertTrue(_is_canvas_delete_request("xóa tất cả hình"))
        self.assertFalse(_is_canvas_delete_request("rút gọn rồi xóa mẫu số"))
        self.assertFalse(_is_canvas_delete_request("tính xác suất"))

    def test_empty_canvas_delete_returns_message_without_requesting_a_plan(self):
        manager = Mock()
        manager.get_state.return_value = {"canvas_objects": {}}
        with patch.object(xuly_chatbot, "state_manager", manager), patch.object(
            xuly_chatbot, "create_plan"
        ) as create_plan:
            response = xuly_chatbot.xuly_thongtin(
                "hãy xóa đối tượng trên canvas", "empty_canvas_test"
            )
        self.assertIn("Canvas hiện đang trống", response["message"]["content"])
        self.assertEqual(response["canvas"], {"add": [], "update": [], "remove": []})
        manager.add_turn.assert_called_once()
        create_plan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
