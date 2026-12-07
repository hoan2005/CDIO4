import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from eval.model_benchmark import CASES, Result, request_for, score, summarize
from orchestrator.llm_client import LLMClient, Model


class ModelBenchmarkTests(unittest.TestCase):
    def test_loads_every_fixture(self):
        for stage, cases in CASES.items():
            with self.subTest(stage=stage):
                self.assertGreaterEqual(len(cases), 2)
                for case in cases:
                    self.assertTrue(request_for(stage, case)[0])

    def test_repair_requires_valid_geometry_without_moving_locked_points(self):
        case = CASES["repair"][0]
        self.assertEqual(score("repair", case, {"success": True, "coordinates": {"M": [2, 1]}}), [])
        self.assertTrue(score("repair", case, {"success": True, "coordinates": {"M": [1, 1]}}))
        self.assertTrue(score("repair", case, {"success": True, "coordinates": {"A": [2, 0]}}))

    def test_reads_units_inside_latex_text_without_requiring_a_calculation(self):
        case = next(item for item in CASES["explain"] if item["id"] == "length-label")
        self.assertEqual(score("explain", case, {"content": r"$AB=9\text{ cm}$", "checks": []}), [])
        self.assertTrue(score("explain", case, {"content": r"$AB=3\text{ cm}$", "checks": []}))

    def test_ranks_pass_rate_before_latency_and_handles_missing_tokens(self):
        def row(model, status, seconds, total=None):
            tokens = {"total": total} if total is not None else {}
            return Result("math", "Example", model, "test", 1, status, seconds, tokens, [])

        summary = summarize([
            row("fast", "pass", 0.4), row("fast", "api_error", 0.1),
            row("reliable", "pass", 2, 10), row("reliable", "pass", 4, 12),
        ])["math"]
        self.assertEqual([item["model"] for item in summary], ["reliable", "fast"])
        self.assertEqual(summary[0]["p50_seconds"], 3)
        self.assertEqual(summary[0]["p95_seconds"], 4)
        self.assertEqual(summary[0]["median_total_tokens"], 11)
        self.assertIsNone(summary[1]["median_total_tokens"])

    def test_collects_provider_token_metadata_without_changing_response(self):
        gemini = Mock()
        gemini.models.generate_content.return_value = SimpleNamespace(
            text='{"content":"x=4"}', usage_metadata=SimpleNamespace(
                prompt_token_count=15, candidates_token_count=6, total_token_count=28,
                thoughts_token_count=7,
            ),
        )
        client = LLMClient(api_key="fake", client=gemini)
        collected = []
        result = client.request_once(
            Model("Gemini", "fixture"), "system", "user", 0,
            stage="math", json_mode=True, on_usage=collected.append,
        )
        self.assertEqual(result, {"content": "x=4"})
        self.assertEqual(collected, [{"input": 15, "output": 6, "thinking": 7, "total": 28}])
        with patch.object(client, "_groq_post", return_value={
            "choices": [{"finish_reason": "stop", "message": {"content": '{"content":"x=4"}'}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20,
                      "completion_tokens_details": {"reasoning_tokens": 2}},
        }):
            client.request_once(client.gpt, "system", "user", 0,
                                stage="math", json_mode=True, on_usage=collected.append)
        self.assertEqual(collected[-1], {"input": 12, "output": 8, "thinking": 2, "total": 20})
