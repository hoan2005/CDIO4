import math
import unittest
from unittest.mock import patch
from uuid import uuid4

from controller import xuly_chatbot
from orchestrator.llm_client import LLMClient
from orchestrator.orchestrator import Orchestrator, PlanValidationError, validate_plan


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
            "Đã vẽ hình và hình chiếu.",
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
                         ["classify", "plan", "plan", "explain"])
        self.assertEqual(calls.call_args_list[0].args[0].provider, "Gemini")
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
        with patch.object(self.client, "request_once", side_effect=[{"skills": ["../prompt"]}, plan]) as calls:
            result = Orchestrator(self.client).create_plan("Vẽ hình lập phương màu xanh, cạnh 5.")
        self.assertIn("Hình lập phương (cube)", calls.call_args.args[1])
        self.assertNotIn("Hình chóp (pyramid)", calls.call_args.args[1])
        self.assertEqual(result["tasks"][0]["input"]["side_length"], 5)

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
