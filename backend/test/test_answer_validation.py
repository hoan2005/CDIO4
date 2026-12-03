import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from chemas.chatbot import ChatRequest
from controller import xuly_chatbot
from math_engine.answer_validation import validate_claims
from orchestrator.llm_client import LLMClient, Model
from router.chatbot import gui_chatbot


def claim(text, kind, **inputs):
    return {"claim": text, "type": kind, "input": inputs}


def tangent(line):
    text = f"Tiếp tuyến là $y={line}$."
    return {"content": text, "checks": [claim(text, "tangent", expression="x^2", at="2", line=line)]}


class MathValidatorTests(unittest.TestCase):
    def test_tangent_checks_contact_and_slope(self):
        for line, reason in (("4*x-5", "Tung độ"), ("3*x-2", "Hệ số góc")):
            with self.subTest(line=line):
                draft = tangent(line)
                report, = validate_claims(draft["content"], draft["checks"])
                self.assertEqual(report["status"], "failed")
                self.assertIn(reason, report["reason"])

    def test_tangent_rejects_singularity_and_corner(self):
        for expression, at in (("(x-1)/(x-1)", "1"), ("abs(x)", "0")):
            with self.subTest(expression=expression):
                check = claim("Tiếp tuyến ngang", "tangent", expression=expression, at=at, line="1")
                self.assertEqual(validate_claims(check["claim"], [check])[0]["status"], "failed")

    def test_supported_checks_and_geometry_coordinates(self):
        checks = [
            claim("Khai triển", "identity", left="(x+1)^2", right="x^2+2*x+1"),
            claim("Giá trị", "function_value", expression="x^2", at="3", expected="9"),
            claim("Đạo hàm", "derivative", expression="x^3", expected="3*x^2"),
            claim("Tập nghiệm", "polynomial_roots", expression="x^2-2", roots=["sqrt(2)", "-sqrt(2)"]),
            claim("Xác suất", "binomial_probability", n=5, k=2, p="1/3", expected="80/243"),
            claim("Độ dài", "geometry", basis="problem_or_derivation", coordinates={"A": [0, 0], "B": [3, 4]},
                  constraint={"type": "segment_length", "points": ["A", "B"], "value": 5}),
        ]
        reports = validate_claims(" ".join(check["claim"] for check in checks), checks)
        self.assertEqual([report["status"] for report in reports], ["verified"] * len(checks))
        checks[3]["input"]["roots"] = ["sqrt(2)"]
        checks[-1]["input"]["basis"] = "illustration"
        reports = validate_claims(" ".join(check["claim"] for check in checks), checks)
        self.assertEqual(reports[3]["status"], "failed")
        self.assertEqual(reports[-1]["status"], "unchecked")

    def test_rejects_invalid_expression_and_claim_not_in_answer(self):
        reports = validate_claims("Lời giải", [
            claim("Lời giải", "identity", left="x.real", right="x"),
            claim("Mệnh đề khác", "unsupported"),
        ])
        self.assertEqual([item["status"] for item in reports], ["failed", "failed"])


class AnswerFlowTests(unittest.TestCase):
    def setUp(self):
        self.conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, self.conversation_id)

    def ask(self, question):
        return gui_chatbot(ChatRequest(message=question, conversation_id=self.conversation_id))

    def test_selected_algebra_skill_requires_context_and_passes_it_to_answer(self):
        llm = LLMClient(api_key="test-gemini")
        llm.groq_key = "test-groq"
        task = {"id": "solve", "operation": "answer", "domain": "algebra"}
        raw_plan = {"needs_symbolic_compute": True, "tasks": [task]}
        context = {"givens": ["(x^2-1)/(x-1)=2"], "variables": ["x"],
                   "conditions": ["x≠1"], "goals": ["Tìm toàn bộ nghiệm thực"]}
        plan = {**raw_plan, "tasks": [{**task, "input": {"math_context": context}}]}
        draft = {"content": "Phương trình vô nghiệm.", "checks": [
            claim("Phương trình vô nghiệm.", "rational_equation", left="(x^2-1)/(x-1)", right="2", solution={}),
        ]}
        with (
            patch.object(xuly_chatbot, "llm_client", llm),
            patch.object(llm, "request_once", side_effect=[{"skills": ["equations"]}, raw_plan, plan, draft]) as call,
            patch("builtins.print"),
        ):
            body = self.ask("Giải phương trình (x^2-1)/(x-1)=2.")
        self.assertEqual(body["message"]["answer_validation"]["ratio"], 1)
        self.assertIn("Phương trình và hệ phương trình", call.call_args_list[1].args[1])
        self.assertIn("thiếu input.math_context", call.call_args_list[2].args[2])
        self.assertIn('"conditions": ["x≠1"]', call.call_args_list[3].args[2])

    def test_answer_only_keeps_one_groq_request_for_answer_and_checks(self):
        llm = LLMClient()
        llm.gpt = Model("Groq", "openai/gpt-oss-20b")
        llm.routes["math"] = (llm.gpt, llm.gemini_answer)
        llm.groq_key = "test-groq"
        draft = tangent("4*x-4")
        completion = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(draft)}}]}
        plan = {"needs_symbolic_compute": True, "tasks": [{"operation": "answer"}]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot, "llm_client", llm),
            patch.object(llm, "_groq_post", return_value=completion) as call,
        ):
            body = self.ask("Tìm tiếp tuyến của y=x^2 tại x=2.")
        call.assert_called_once()
        payload = call.call_args.kwargs["json"]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_completion_tokens"], 8192)
        self.assertFalse(payload["include_reasoning"])
        self.assertNotIn("reasoning_format", payload)
        self.assertEqual(body["message"]["content"], draft["content"])
        self.assertEqual(body["message"]["answer_validation"]["ratio"], 1)

    def test_figure_applies_checks_and_retries_only_the_answer(self):
        draft = tangent("4*x-4")
        plan = {"needs_symbolic_compute": True, "tasks": [
            {"id": "plot", "domain": "calculus", "operation": "draw_function",
             "depends_on": [], "input": {"expression": "x^2", "tangent_at": 2}},
            {"id": "solve", "operation": "answer", "depends_on": [], "input": {"math_context": {
                "givens": ["y=x^2", "x=2"], "variables": ["x"], "conditions": [],
                "goals": ["Tìm tiếp tuyến"],
            }}},
        ]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[tangent("3*x-2"), draft]) as call,
            patch("builtins.print"),
        ):
            body = self.ask("Vẽ đồ thị và tìm tiếp tuyến tại x=2 của y=x^2.")
        self.assertTrue(body["success"])
        self.assertEqual(len(body["canvas"]["add"]), 1)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args.kwargs["stage"], "explain")
        self.assertIn("Hệ số góc tiếp tuyến tính được 4", call.call_args.args[1])
        self.assertIn('"goals": ["Tìm tiếp tuyến"]', call.call_args.args[1])
        self.assertEqual(body["message"]["answer_validation"]["attempts"], 2)
        self.assertEqual(body["message"]["content"], draft["content"])

    def test_failed_answer_cannot_appear_by_dropping_or_downgrading_the_check(self):
        draft = tangent("3*x-2")
        skipped = {"content": draft["content"], "checks": [claim(draft["content"], "unsupported")]}
        plan = {"needs_symbolic_compute": True, "tasks": [{"operation": "answer"}]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[draft, skipped, skipped]) as call,
            patch("builtins.print"),
        ):
            body = self.ask("Tìm tiếp tuyến của y=x^2 tại x=2.")
        self.assertFalse(body["success"])
        self.assertEqual(call.call_count, 3)
        message = body["message"]
        self.assertIn("gửi lại câu hỏi", message["content"])
        self.assertNotIn("3*x-2", json.dumps(message))
        self.assertEqual(message["answer_validation"]["ratio"], 0)

    def test_unsupported_claims_count_toward_total(self):
        draft = tangent("4*x-4")
        extra = "Ta kiểm tra thêm ý b bằng hình."
        draft["content"] += "\n\n" + extra
        draft["checks"].append(claim(extra, "unsupported"))
        with patch.object(xuly_chatbot.llm_client, "generate_json", return_value=draft) as call:
            content, report = xuly_chatbot._generate_final_answer("Đề toán", True)
        call.assert_called_once()
        self.assertEqual(content, draft["content"])
        self.assertEqual(report["status"], "partial")
        self.assertEqual((report["passed"], report["total"], report["ratio"]), (1, 2, 0.5))
        self.assertEqual(report["checks"][1]["claim"], extra)

    def test_theory_does_not_request_checks(self):
        plan = {"needs_symbolic_compute": False, "tasks": [{"operation": "answer"}]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot.llm_client, "generate_text", return_value="Định nghĩa tiếp tuyến.") as plain,
            patch.object(xuly_chatbot.llm_client, "generate_json") as structured,
            patch("builtins.print"),
        ):
            body = self.ask("Nêu định nghĩa của tiếp tuyến.")
        plain.assert_called_once()
        structured.assert_not_called()
        self.assertEqual(body["message"]["answer_validation"]["status"], "not_required")
        self.assertIsNone(body["message"]["answer_validation"]["ratio"])


if __name__ == "__main__":
    unittest.main()
