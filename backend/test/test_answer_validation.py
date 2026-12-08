import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from chemas.chatbot import ChatRequest
from controller import xuly_chatbot
from math_engine.answer_validation import validate_claims
from test_chat_response_strategy import review_result
from orchestrator.llm_client import LLMClient, Model
from router.chatbot import gui_chatbot


def claim(text, kind, **inputs):
    return {"claim": text, "type": kind, "input": inputs}


def tangent(line):
    text = f"Tiếp tuyến là $y={line}$."
    return {"content": text, "checks": [claim(text, "tangent", expression="x^2", at="2", line=line)]}


class MathValidatorTests(unittest.TestCase):
    def test_cube_diagonal_requires_the_positive_side_assumption(self):
        formula = r"$AC'=a\sqrt{3}$"
        check = claim(formula, "identity", left="sqrt(3*a^2)", right="a*sqrt(3)")
        self.assertEqual(validate_claims(formula, [check])[0]["status"], "failed")
        check["input"]["positive_symbols"] = ["a"]
        self.assertEqual(validate_claims(formula, [check])[0]["status"], "verified")
        wrong = r"$AC'=a\sqrt{2}$"
        check["claim"] = wrong
        check["input"]["right"] = "a*sqrt(2)"
        self.assertEqual(validate_claims(wrong, [check])[0]["status"], "failed")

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

    def test_cubic_derivative_and_tangent_accept_display_notation(self):
        expression = "x^{3}−3x+2"
        content = r"$f'(x)=\frac{d}{dx}(x^{3}-3x+2)=3x^2-3$. Vậy $y = 9x - 14$."
        checks = [
            claim("f'(x)=3x^{2}-3", "derivative", expression=expression, expected="3x^{2}−3"),
            claim("y=9x−14", "tangent", expression=expression, at="2", line="y = 9x−14"),
        ]
        self.assertEqual([report["status"] for report in validate_claims(content, checks)], ["verified", "verified"])

        wrong = content.replace("9x - 14", "9x - 13")
        checks[1] = claim("y=9x−13", "tangent", expression=expression, at="2", line="y = 9x−13")
        report = validate_claims(wrong, checks)[1]
        self.assertEqual(report["status"], "failed")
        self.assertIn("Tung độ điểm tiếp xúc", report["reason"])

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

    def test_trig_calculus_checks_link_display_math_to_calculator_notation(self):
        content = r"""
Xét $f(x)=2\cos x+x$.
$$
\begin{aligned}
f(0)&=2\cos(0)+0=2,\\
f\left(\dfrac{\pi}{2}\right)&=2\cdot\cos\left(\frac{\pi}{2}\right)+\frac{\pi}{2}=\frac{\pi}{2}.
\end{aligned}
$$
Ta có \(f′(x)=-2\sin x+1\) và $\sin\frac{\pi}{6}=\frac12$.
Tại điểm tới hạn, $f(\pi/6)=\sqrt{3}+\dfrac{\pi}{6}$.
"""
        checks = [
            claim(r"\sin\frac{\pi}{6}=\frac12", "identity", left=r"\sin\frac{\pi}{6}", right="1/2"),
            claim(r"f(0)=2\*cos(0)+0=2", "identity", left="2*cos(0)+0", right="2"),
            claim(r"f(\frac{\pi}{2})=2*cos(\frac{\pi}{2})+\frac{\pi}{2}=\frac{\pi}{2}",
                  "identity", left="2*cos(pi/2)+pi/2", right="pi/2"),
            claim(r"f'(x) = -2\sin x + 1", "identity", left="-2*sin(x)+1", right="-2*sin(x)+1"),
            claim(r"f\left(\frac{\pi}{6}\right)=\sqrt{3}+\frac{\pi}{6}",
                  "function_value", expression=r"2\cos x+x", at=r"\frac{\pi}{6}", expected="sqrt(3)+pi/6"),
        ]
        reports = validate_claims(content, checks)
        self.assertEqual([report["status"] for report in reports], ["verified"] * 5, reports)
        self.assertEqual([report["type"] for report in reports],
                         ["identity", "function_value", "function_value", "derivative", "function_value"])
        escaped = content.replace(r"\sin", r"\\sin").replace(r"\frac", r"\\frac")
        self.assertEqual([report["status"] for report in validate_claims(escaped, checks)], ["verified"] * 5)

        altered = content.replace(r"f′(x)=-2\sin x+1", r"f′(x)=2\sin x+1")
        self.assertEqual(validate_claims(altered, checks)[3]["status"], "unchecked")
        bad_derivative = {**checks[3], "claim": "f'(x)=2*sin(x)+1"}
        self.assertEqual(validate_claims(altered, [bad_derivative])[0]["status"], "failed")
        self.assertEqual(validate_claims(altered.replace(r"$f(x)=2\cos x+x$", "hàm số"),
                                         [bad_derivative])[0]["status"], "unchecked")

        wrong_value = claim(r"$f(\pi/6)=\sqrt{2}+\pi/6$", "function_value",
                            expression="2*cos(x)+x", at="pi/6", expected=r"$\sqrt{3}+\pi/6$")
        self.assertEqual(validate_claims(wrong_value["claim"], [wrong_value])[0]["status"], "unchecked")
        self.assertEqual(validate_claims(r"$f(0)=2.1$", [checks[1]])[0]["status"], "unchecked")
        short_check = claim("f(0)=2", "function_value", expression="2*cos(x)+x", at="0", expected="2")
        self.assertEqual(validate_claims("f(0)=20", [short_check])[0]["status"], "unchecked")
        self.assertEqual(validate_claims(content, [short_check])[0]["status"], "verified")
        wrong_step = content.replace(r"2\cos(0)+0=2", r"2\cos(0)+1=2")
        self.assertEqual(validate_claims(wrong_step, [short_check])[0]["status"], "failed")

    def test_unchecked_reports_identify_the_requested_check_and_reason(self):
        reports = validate_claims("Lời giải", [
            claim("Lời giải", "identity", left="x.real", right="x"),
            claim("C(5,2)=10", "combinatorics", n=5, k=2, operation="combination", expected=10),
        ])
        invalid, unmatched = reports
        self.assertEqual(invalid["type"], "identity")
        self.assertEqual(invalid["status"], "unchecked")
        self.assertEqual(unmatched["status"], "unchecked")
        self.assertEqual(unmatched["type"], "combinatorics")
        self.assertEqual(unmatched["proposed_claim"], "C(5,2)=10")
        self.assertIn("không khớp", unmatched["reason"])
        self.assertNotIn("chưa hỗ trợ", unmatched["reason"])

        unsupported, = validate_claims("Lời giải", [claim("Lời giải", "unsupported")])
        self.assertEqual(unsupported["status"], "unchecked")
        self.assertEqual(unsupported["type"], "unsupported")
        self.assertIn("chưa hỗ trợ", unsupported["reason"])

    def test_probability_checks_match_equivalent_latex_in_answer(self):
        content = (
            r"Chọn bi đỏ $\binom{3}{1} = 3$ và bi xanh $\binom{2}{1}=2$. "
            r"Tổng số cách là \(\binom{5}{2}=10\). "
            r"Vậy $$P(A)=\dfrac{6}{10}=\frac{3}{5}.$$"
        )
        checks = [
            claim("C(3,1)=3", "combinatorics", n=3, k=1, operation="combination", expected="3"),
            claim("C(2,1)=2", "combinatorics", n=2, k=1, operation="combination", expected="2"),
            claim("C(5,2)=10", "combinatorics", n=5, k=2, operation="combination", expected="10"),
            claim("6/10 = 3/5", "identity", left="6/10", right="3/5"),
        ]
        self.assertEqual([item["status"] for item in validate_claims(content, checks)], ["verified"] * 4)
        wrong = content.replace(r"\frac{3}{5}", r"\frac{3}{50}")
        self.assertEqual(validate_claims(wrong, checks)[-1]["status"], "unchecked")

    def test_area_checks_match_aligned_formulas_and_calculate_all_three(self):
        content = r"""
$$
\begin{aligned}
S_\text{xq} &= 2 \times \left(4+3\right) \times 5 \\
            &= 70\,\mathrm{cm}^2, \\
S_\mathrm{đáy} &= 2 \cdot 4\,\cdot 3 = 24\,\mathrm{cm}^2, \\
S_{tp} &= 70+24 = 94\,\mathrm{cm}^{2}.
\end{aligned}
$$
"""
        checks = [
            claim(r"S_{xq} = 2 \cdot (4 + 3) \cdot 5", "identity", left="2*(4+3)*5", right="70"),
            claim(r"S_{\text{đáy}} = 2 \cdot 4 \cdot 3", "identity", left="2*4*3", right="24"),
            claim("S_{tp} = 70 + 24", "identity", left="70+24", right="94"),
        ]
        self.assertEqual([item["status"] for item in validate_claims(content, checks)], ["verified"] * 3)
        wrong = content.replace(r"94\,\mathrm{cm}", r"93\,\mathrm{cm}")
        self.assertEqual(validate_claims(wrong, checks)[2]["status"], "failed")

    def test_formula_matching_rejects_changed_value_or_label(self):
        content = r"$$S_{tp}=7+24=31\,\mathrm{cm}^2$$"
        checks = [
            claim("S_{tp} = 7 + 2", "identity", left="7+2", right="9"),
            claim("S_{xq} = 7 + 24", "identity", left="7+24", right="31"),
            claim(r"S_{tp} = 31\,\mathrm{m}^2", "identity", left="7+24", right="31"),
        ]
        self.assertEqual([item["status"] for item in validate_claims(content, checks)], ["unchecked"] * 3)

    def test_cycle_totals_match_checks_that_skip_the_sum_of_edge_names(self):
        content = r"""
$S_1=AB+BC+CD+DA=10+12+14+9=45$.
\[
\begin{aligned}
S_{2} &= AB+BD+DC+CA\\
      &= 10+11+14+11\\
      &= 46.
\end{aligned}
\]
$$S_3=AC+CB+BD+DA=11+12+11+9=43$$
"""
        checks = [
            claim("$S_1=10+12+14+9=45$", "identity", left="10+12+14+9", right="45"),
            claim("$S_{2}=10+11+14+11=46$", "identity", left="10+11+14+11", right="46"),
            claim("$S_3=11+12+11+9=43$", "identity", left="11+12+11+9", right="43"),
        ]
        reports = validate_claims(content, checks)
        self.assertEqual([item["status"] for item in reports], ["verified"] * 3, reports)
        bare_aligned = content.replace(r"\[", "").replace(r"\]", "")
        unicode_subscript = {**checks[1], "claim": "$S₂=10+11+14+11=46$"}
        self.assertEqual(validate_claims(bare_aligned, [unicode_subscript])[0]["status"], "verified")

        wrong_label = {**checks[0], "claim": "$S_2=10+12+14+9=45$"}
        self.assertEqual(validate_claims(content, [wrong_label])[0]["status"], "unchecked")
        wrong_end = content.replace("11+12+11+9=43", "11+12+11+9=430")
        self.assertEqual(validate_claims(wrong_end, [checks[2]])[0]["status"], "unchecked")
        wrong_step = content.replace("11+12+11+9=43", "11+12+11+8=11+12+11+9=43")
        self.assertEqual(validate_claims(wrong_step, [checks[2]])[0]["status"], "failed")

    def test_probability_checks_link_the_formula_when_the_prose_differs(self):
        content = (
            r"Tổng số cách chọn 2 bi từ 5 bi: $\binom{5}{2}=10$. "
            r"Chọn mỗi màu một viên: $\binom{3}{1}\cdot\binom{2}{1} = 6$. "
            r"Vậy $$P=\dfrac{6}{10}=\dfrac{3}{5}.$$"
        )
        checks = [
            claim(r"Tổng số cách chọn 2 viên từ 5 viên là $\binom{5}{2} = 10$.",
                  "combinatorics", n=5, k=2, operation="combination", expected=10),
            claim(r"Số cách chọn đúng 1 viên đỏ và 1 viên xanh là $\binom{3}{1} \times \binom{2}{1}=6$.",
                  "identity", left="3*2", right="6"),
            claim(r"Xác suất là $\frac{6}{10} = \frac{3}{5}$.", "identity", left="6/10", right="3/5"),
            claim(r"Xác suất lấy đúng 1 viên đỏ là $3/5$.", "hypergeometric_probability",
                  total=5, marked=3, draws=2, hits=1, expected="3/5"),
        ]
        reports = validate_claims(content, checks)
        self.assertEqual([item["status"] for item in reports], ["verified"] * 4)
        self.assertEqual(reports[-1]["claim"], "$3/5$")

        wrong = content.replace(r"\dfrac{3}{5}", r"\dfrac{3}{50}")
        self.assertEqual(validate_claims(wrong, checks)[-1]["status"], "unchecked")


class AnswerFlowTests(unittest.TestCase):
    def setUp(self):
        self.conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, self.conversation_id)

    def ask(self, question):
        return gui_chatbot(ChatRequest(message=question, conversation_id=self.conversation_id))

    def test_probability_calculation_retries_when_answer_is_wrong(self):
        def draft(value):
            numerator, denominator = value.split("/")
            return {
                "content": rf"Xác suất là $P(A)=\dfrac{{{numerator}}}{{{denominator}}}$.",
                "checks": [claim(f"P(A)={value}", "hypergeometric_probability",
                                 total=5, marked=3, draws=2, hits=1, expected=value)],
            }

        question = "Hộp có 3 bi đỏ và 2 bi xanh. Rút cùng lúc 2 bi. Tính xác suất rút đúng 1 bi đỏ."
        correct = draft("3/5")
        plan = {"needs_symbolic_compute": True, "tasks": [{"operation": "answer"}]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[draft("12/25"), correct]) as call,
            patch.object(xuly_chatbot, "review_answer", return_value=[]),
            patch("builtins.print"),
        ):
            body = self.ask(question)
        self.assertTrue(body["success"])
        self.assertEqual(body["message"]["content"], correct["content"])
        report = body["message"]["answer_validation"]
        self.assertEqual((report["attempts"], report["passed"], report["total"]), (2, 1, 1))
        self.assertIn("Xác suất rút không hoàn lại tính được 3/5", call.call_args.args[1])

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
            patch.object(llm, "request_once", side_effect=[
                {"skills": ["equations"]}, raw_plan, plan,
                draft, review_result(final_formula="passed"),
            ]) as call,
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
            patch.object(xuly_chatbot, "review_answer", return_value=[]),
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
            patch.object(xuly_chatbot, "review_answer", return_value=[]),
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

    def test_draws_cube_and_uses_answer_task_to_return_the_symbolic_diagonal(self):
        question = (
            "Vẽ hình lập phương ABCD.A'B'C'D' cạnh tùy ý. Vẽ đường chéo khối AC' "
            "và nêu công thức tính độ dài đường chéo khối theo cạnh a."
        )
        formula = r"$AC'=a\sqrt{3}$"
        plan = {"visual_dimension": "3d", "tasks": [
            {"id": "cube", "operation": "draw_cube", "input": {"side_length": 1}},
            {"id": "diagonal", "operation": "draw_line", "depends_on": ["cube"],
             "input": {"points": ["A", "C'"], "extent": "segment"}},
            {"id": "formula", "operation": "answer", "depends_on": ["diagonal"], "input": {
                "question": "Nêu công thức độ dài AC' theo cạnh a.",
                "math_context": {"givens": ["ABCD.A'B'C'D' là hình lập phương cạnh a"],
                                 "variables": ["a"], "conditions": ["a > 0"], "goals": ["Độ dài AC'"]},
            }},
        ]}
        draft = {"content": f"Với cạnh $a>0$, đường chéo khối là {formula}.", "checks": [
            claim(formula, "identity", left="sqrt(3*a^2)", right="a*sqrt(3)", positive_symbols=["a"]),
        ]}
        with (
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"skills": ["cube"]}, plan,
                draft, review_result(final_formula="passed", figure_consistency="passed"),
            ]) as call,
            patch("builtins.print"),
        ):
            response = self.ask(question)

        self.assertTrue(response["success"], response)
        self.assertEqual([obj["kind"] for obj in response["canvas"]["add"]], ["cube", "line"])
        self.assertEqual(response["message"]["content"], draft["content"])
        self.assertEqual(response["message"]["answer_validation"]["ratio"], 1)
        self.assertEqual(call.call_args_list[2].kwargs["stage"], "explain")
        prompt = call.call_args_list[2].args[1]
        self.assertIn('"answer_questions": ["Nêu công thức độ dài AC\' theo cạnh a."]', prompt)
        self.assertIn('"conditions": ["a > 0"]', prompt)

    def test_draws_and_solves_the_square_pyramid_in_one_request_without_a_model(self):
        question = (
            "Vẽ hình chóp S.ABCD, trong đó đáy ABCD là hình vuông và SA vuông góc "
            "với mặt phẳng đáy. Tính thể tích theo cạnh đáy a và chiều cao h."
        )
        with (
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=AssertionError("unexpected model call")),
            patch.object(xuly_chatbot.llm_client, "generate_text", side_effect=AssertionError("unexpected model call")),
            patch("builtins.print"),
        ):
            response = self.ask(question)
            repeated = self.ask(question)

        self.assertTrue(response["success"], response)
        pyramid, marker = response["canvas"]["add"]
        self.assertEqual(pyramid["base_order"], ["A", "B", "C", "D"])
        self.assertEqual(pyramid["vertices"]["A"][:2], pyramid["vertices"]["S"][:2])
        self.assertEqual(pyramid["faces"][0], ["A", "B", "C", "D"])
        self.assertEqual(marker["points"], ["S", "A", "B"])
        self.assertTrue(marker["right_angle"])
        message = response["message"]
        self.assertIn("$SA=h$", message["content"])
        self.assertIn(r"$V=\dfrac{a^2 h}{3}$", message["content"])
        self.assertEqual(message["answer_validation"]["ratio"], 1)
        self.assertEqual(
            [check["label"] for check in message["answer_validation"]["checks"]],
            ["Diện tích đáy ABCD", "Thể tích hình chóp S.ABCD"],
        )
        self.assertEqual(message["verified_geometry"], [
            "Hình bình hành ABCD", "AB ⟂ BC", "AB = BC", "SA ⟂ (ABCD)",
        ])
        self.assertEqual(response["validation"][0]["validation_level"], "python_verified")
        self.assertEqual(repeated["message"]["content"], message["content"])
        self.assertEqual(repeated["message"]["verified_geometry"], message["verified_geometry"])
        self.assertEqual(repeated["canvas"]["add"], [])
        self.assertEqual(repeated["canvas"]["update"], [])

    def test_symbolic_pyramid_volume_rejects_a_missing_factor_of_one_third(self):
        formula = "$V=a^2 h$"
        [check] = validate_claims(formula, [
            claim(formula, "pyramid_volume", base_area="a^2", height="h", expected="a^2*h"),
        ])
        self.assertEqual(check["status"], "failed")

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

    def test_answer_appears_without_a_check_list(self):
        draft = {"content": "Lời giải có kết quả $x=2$."}
        plan = {"needs_symbolic_compute": True, "tasks": [{"operation": "answer"}]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot.llm_client, "generate_json", return_value=draft) as call,
            patch.object(xuly_chatbot, "review_answer", return_value=[]),
            patch("builtins.print"),
        ):
            body = self.ask("Giải phương trình x+1=3.")
        call.assert_called_once()
        self.assertTrue(body["success"])
        self.assertEqual(body["message"]["content"], draft["content"])
        report = body["message"]["answer_validation"]
        self.assertEqual(report["status"], "partial")
        self.assertEqual((report["passed"], report["total"], report["ratio"]), (0, 0, None))

    def test_incomplete_check_is_reported_without_hiding_the_answer(self):
        draft = tangent("4*x-4")
        extra = "Đạo hàm là $2x$."
        draft["content"] += "\n\n" + extra
        draft["checks"].append(claim(extra, "derivative", expression="x^2"))
        with patch.object(xuly_chatbot.llm_client, "generate_json", return_value=draft) as call:
            content, report = xuly_chatbot._generate_final_answer("Đề toán", True)
        call.assert_called_once()
        self.assertEqual(content, draft["content"])
        self.assertEqual((report["passed"], report["total"], report["ratio"]), (1, 2, 0.5))
        self.assertEqual(report["checks"][1]["status"], "unchecked")
        self.assertEqual(report["checks"][1]["claim"], extra)

    def test_theory_can_return_an_empty_check_list(self):
        plan = {"needs_symbolic_compute": False, "tasks": [{"operation": "answer"}]}
        with (
            patch.object(xuly_chatbot, "create_plan", return_value=plan),
            patch.object(xuly_chatbot.llm_client, "generate_json", side_effect=[
                {"content": "Định nghĩa tiếp tuyến.", "checks": []}, review_result(),
            ]) as structured,
            patch("builtins.print"),
        ):
            body = self.ask("Nêu định nghĩa của tiếp tuyến.")
        self.assertEqual([call.kwargs["stage"] for call in structured.call_args_list], ["math", "answer_review"])
        self.assertEqual(body["message"]["answer_validation"]["status"], "not_required")
        self.assertIsNone(body["message"]["answer_validation"]["ratio"])


if __name__ == "__main__":
    unittest.main()
