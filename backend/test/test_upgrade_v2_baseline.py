"""Hành vi đích dùng để ghi nhận các lỗi tồn tại ở giai đoạn 00."""

from math import dist
import unittest
from unittest.mock import patch

from controller import xuly_chatbot as chatbot
from controller.answer_review import CRITERIA
from controller.execution_controller import ExecutionController
from geometry_validator.construction_solver import ConstructionSolver
from geometry_validator.geometry_model import recompute_dependents
from math_engine.answer_validation import validate_claims
from state.state_manager import StateManager


class GeometryBaselineTests(unittest.TestCase):
    def setUp(self):
        self.state = StateManager()
        self.conversation = "baseline"
        self.old_coordinates = {"A": [0, 0], "B": [3, 0], "C": [0, 4]}
        self.new_coordinates = {"A": [10, 10], "B": [14, 10], "C": [10, 13]}

    def run_plan(self, message, operation, task_input, **task_fields):
        plan = {
            "problem_type": "geometry",
            "visual_dimension": "2d",
            "needs_visual": True,
            "tasks": [{
                "id": "task_1", "operation": operation, "domain": "geometry",
                "depends_on": [], "input": task_input, **task_fields,
            }],
            "_canvas_confirmation": "Đã xử lý hình.",
        }
        with (
            patch.object(chatbot, "state_manager", self.state),
            patch.object(chatbot, "execution_controller", ExecutionController(self.state)),
            patch.object(chatbot, "create_plan", return_value=plan),
        ):
            return chatbot.xuly_thongtin(message, self.conversation)

    def draw_triangle(self, coordinates):
        response = self.run_plan(
            "Dựng một tam giác ABC độc lập.", "draw_polygon_2d",
            {"vertices": ["A", "B", "C"], "coordinates": coordinates},
        )
        self.assertTrue(response["success"], response)
        return response["canvas"]["add"][0]

    def test_two_independent_triangles_with_label_abc(self):
        first = self.draw_triangle(self.old_coordinates)
        second = self.draw_triangle(self.new_coordinates)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["label"], second["label"])
        response = self.run_plan(
            "Dời đỉnh A của tam giác thứ nhất sang (1, 0).", "update_object",
            {"coordinates": {"A": [1, 0]}}, object_id=first["id"],
        )
        self.assertTrue(response["success"], response)
        self.assertNotIn(second["id"], {obj["id"] for obj in response["canvas"]["update"]})

    def test_new_figure_uses_its_own_explicit_coordinates(self):
        self.draw_triangle(self.old_coordinates)
        second = self.draw_triangle(self.new_coordinates)
        self.assertEqual(second["coordinates"], self.new_coordinates)

    def test_point_update_keeps_saved_segment_length(self):
        for name, position in (("A", [0, 0]), ("B", [3, 0])):
            self.state.add_object(self.conversation, {
                "id": name, "kind": "point", "dimension": "2d",
                "label": name, "position": position,
            })
        self.state.set_constraint(self.conversation, "length_AB", {
            "type": "segment_length", "segment": ["A", "B"], "length": 3,
            "object_ids": ["A", "B"], "status": "verified",
        })
        self.run_plan(
            "Dời A tới (1, 0) và giữ AB bằng 3.", "update_object",
            {"position": [1, 0]}, object_id="A",
        )
        state = self.state.get_state(self.conversation)
        # Giữ độ dài bằng cách giải hệ hoặc từ chối cập nhật đều hợp lệ.
        a, b = (state["canvas_objects"][name]["position"] for name in ("A", "B"))
        self.assertAlmostEqual(dist(a, b), 3)

    def test_point_update_does_not_evaluate_independent_construction(self):
        def point(name, x, construction=None):
            obj = {"kind": "point", "label": name, "position": [x, 0]}
            if construction:
                obj["constructions"] = {name: {
                    "construct": "midpoint", "depends_on": construction,
                }}
            return obj

        objects = {
            "a": point("A", 0), "b": point("B", 4), "m": point("M", 2, ["A", "B"]),
            "c": point("C", 10), "d": point("D", 14), "n": point("N", 12, ["C", "D"]),
        }
        solver = ConstructionSolver()
        midpoint = solver._operations["midpoint"]
        calls = []

        def record_midpoint(points, params):
            calls.append(points)
            return midpoint(points, params)

        solver.register("midpoint", record_midpoint)
        updates, _ = recompute_dependents(objects, {"A": [2, 0]}, solver)
        self.assertEqual(updates["m"]["position"], [3, 0])
        self.assertNotIn("n", updates)
        self.assertEqual(len(calls), 1, calls)


class VerificationBaselineTests(unittest.TestCase):
    def generate_answer(self, prompt, claim, kind, check_input, *, stage="math"):
        draft = {"content": claim, "checks": [
            {"claim": claim, "type": kind, "input": check_input},
        ]}
        review = {
            criterion: {"status": "passed", "reason": "Rà soát mẫu chấp nhận lời giải."}
            for criterion in CRITERIA
        }

        def respond(*args, stage, **kwargs):
            return review if stage == "answer_review" else draft

        with patch.object(chatbot.llm_client, "generate_json", side_effect=respond):
            return chatbot._generate_final_answer(
                prompt, needs_symbolic_compute=True, stage=stage, review=True,
            )[1]

    def test_visible_polynomial_answer_missing_negative_root_is_not_verified(self):
        report = self.generate_answer(
            "Giải x² = 1 trên tập số thực.", "$x=1$", "polynomial_roots",
            {"expression": "x^2-1", "variable": "x", "roots": [-1, 1]},
        )
        self.assertNotEqual(report["status"], "verified", report)

    def test_trigonometric_equation_requires_all_solution_families(self):
        report = self.generate_answer(
            "Giải sin(x) = 1/2 trên tập số thực.",
            r"Nghiệm duy nhất là $x=\frac{\pi}{6}$.",
            "substitution",
            {"expression": "sin(x)", "values": {"x": "pi/6"}, "expected": "1/2"},
        )
        self.assertNotEqual(report["status"], "verified", report)

    def test_complex_polynomial_roots_can_be_verified(self):
        claim = r"$S=\{-i,i\}$"
        checks = validate_claims(claim, [{
            "claim": claim, "type": "polynomial_roots",
            "input": {"expression": "x^2+1", "variable": "x", "domain": "complex", "roots": ["-i", "i"]},
        }])
        self.assertEqual(checks[0]["status"], "verified", checks)

    def test_illustrative_coordinates_cannot_verify_a_numeric_length(self):
        state = {"canvas_objects": {"triangle": {
            "id": "triangle", "kind": "polygon", "drawing_mode": "sketch",
            "coordinates": {"A": [0, 0], "B": [3, 0], "C": [0, 4]},
        }}}
        prompt = chatbot.build_final_answer_user_prompt(
            "after_drawing", "Vẽ phác tam giác ABC và cho biết có đủ dữ kiện tính AB không.",
            points=chatbot._collect_state_points(state),
            objects=chatbot._canvas_answer_objects(state),
        )
        report = self.generate_answer(
            prompt, "$AB=3$", "geometry", {
                "basis": "problem_or_derivation",
                "constraint": {"type": "segment_length", "segment": ["A", "B"], "length": 3},
                "coordinates": {"A": [0, 0], "B": [3, 0]},
            }, stage="explain",
        )
        self.assertNotEqual(report["status"], "verified", report)
