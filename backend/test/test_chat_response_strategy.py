import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from controller import xuly_chatbot
from controller.answer_review import CRITERIA
from main import app
from orchestrator.llm_client import LLMClient
from controller.final_answer_prompt import build_final_answer_user_prompt


def review_result(**criteria):
    return {
        name: {"status": criteria.get(name, "not_applicable"), "reason": label}
        for name, label in CRITERIA.items()
    }


class ChatResponseStrategyTests(unittest.TestCase):
    def setUp(self):
        self.llm = LLMClient(api_key="test-gemini")
        self.llm.groq_key = "test-groq"

    def test_api_honors_explicit_mode_and_revises_mismatch_against_rendered_figure(self):
        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        plan = {"tasks": [
            {"operation": "draw_cube", "input": {
                "side_length": 4, "drawing_mode": "sketch",
                "measurement_labels": [{"kind": "length", "points": ["A", "B"], "text": "4 cm"}],
            }},
            {"operation": "answer", "input": {"question": "Tính thể tích"}},
        ]}
        wrong = {"content": r"Cạnh $AX$ dài 3 cm, nên $V=3^3=27\,\mathrm{cm}^2$.", "checks": []}
        correct = {"content": r"Cạnh $AB$ dài 4 cm, nên $V=4^3=64\,\mathrm{cm}^3$.", "checks": [{
            "claim": r"$V=4^3=64\,\mathrm{cm}^3$", "type": "identity", "input": {"left": "4^3", "right": "64"},
        }]}
        with (
            patch.object(xuly_chatbot, "llm_client", self.llm),
            patch.object(self.llm, "request_once", side_effect=[
                {"skills": ["cube"]}, plan, wrong,
                review_result(final_formula="failed", substitution="failed", units="failed", figure_consistency="failed"),
                correct, review_result(final_formula="passed", substitution="passed", units="passed", figure_consistency="passed"),
            ]) as calls,
            patch("builtins.print"),
            TestClient(app) as client,
        ):
            response = client.post("/chat/stream", json={
                "message": "Vẽ hình lập phương cạnh 4 cm và tính thể tích.",
                "conversation_id": conversation_id, "response_mode": "detailed",
            })
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[-1]["type"], "result")
        payload = events[-1]["data"]
        self.assertEqual(len(payload["canvas"]["add"]), 1)
        self.assertEqual(payload["message"]["content"], correct["content"])
        report = payload["message"]["answer_validation"]
        self.assertEqual((report["status"], report["attempts"], report["ratio"]), ("verified", 2, 1))
        self.assertEqual(len(report["review"]), 5)
        answer_prompt = calls.call_args_list[2].args[2]
        self.assertIn('"response_depth": "detailed"', answer_prompt)
        self.assertIn('"answer_style": "structured"', answer_prompt)
        self.assertIn("draw_and_compute", calls.call_args_list[2].args[1])
        review_context = json.loads(calls.call_args_list[3].args[2])["problem_context"]
        self.assertIn('"drawing_mode": "sketch"', review_context)
        self.assertIn('"text": "4 cm"', review_context)
        self.assertIn('"criterion": "units"', calls.call_args_list[4].args[2])
        self.assertIn('"criterion": "figure_consistency"', calls.call_args_list[4].args[2])
        self.assertEqual([call.kwargs["stage"] for call in calls.call_args_list], [
            "classify", "plan", "explain", "answer_review", "explain", "answer_review",
        ])

    def test_failed_review_cannot_be_bypassed_by_repeating_the_same_draft(self):
        draft = {"content": r"$(x+1)^2=x^2+1$", "checks": []}
        with (
            patch.object(xuly_chatbot, "llm_client", self.llm),
            patch.object(self.llm, "request_once", side_effect=[
                draft, review_result(expansion="failed"), draft, draft,
            ]) as calls,
        ):
            content, report = xuly_chatbot._generate_final_answer("Khai triển (x+1)^2", True, review=True)
        self.assertNotEqual(content, draft["content"])
        self.assertEqual((report["status"], report["attempts"]), ("failed", 3))
        self.assertEqual(report["review"][0]["criterion"], "expansion")
        self.assertEqual(sum(call.kwargs["stage"] == "answer_review" for call in calls.call_args_list), 1)

    def test_concise_preference_goes_into_the_final_prompt(self):
        prompt = build_final_answer_user_prompt(
            "math_only", "Nêu định nghĩa đường tròn.", response_mode="concise",
        )
        payload = json.loads(prompt.rsplit("\n", 1)[-1])
        self.assertEqual(payload["response_depth"], "concise")
        self.assertEqual(payload["answer_style"], "direct")
