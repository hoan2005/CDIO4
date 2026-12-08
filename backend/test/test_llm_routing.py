import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from google.genai import types

from controller import xuly_chatbot
from main import app
from orchestrator.llm_client import LLMClient, LLMClientError, repair_attempt_budget, trace_llm
from test_chat_response_strategy import review_result


class LLMRoutingTests(unittest.TestCase):
    def setUp(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-groq"}, clear=True), patch(
            "orchestrator.llm_client.load_dotenv",
        ):
            self.client = LLMClient(api_key="test-gemini")

    def test_records_only_successful_fallback_in_trace(self):
        primary, fallback = self.client.routes["math"]
        with patch.object(self.client, "request_once", side_effect=[
            LLMClientError("server error", status_code=500), "x = 2",
        ]) as call:
            with trace_llm() as trace:
                self.assertEqual(self.client.generate_text("system", "user"), "x = 2")
        self.assertEqual([c.args[0] for c in call.call_args_list], [primary, fallback])
        self.assertEqual(trace.models, [
            {"stage": "math", "provider": fallback.provider, "model": fallback.model},
        ])

    def test_all_quota_errors_return_429(self):
        with patch.object(self.client, "request_once", side_effect=LLMClientError("quota", status_code=429)) as call:
            with self.assertRaises(LLMClientError) as raised:
                self.client.generate_text("system", "user")
        self.assertEqual(call.call_count, 2)
        self.assertTrue(raised.exception.rate_limited)

    def test_permanent_error_moves_to_fallback_model(self):
        with patch.object(
            self.client, "request_once", side_effect=[LLMClientError("unknown model", status_code=404), "ok"],
        ) as call:
            self.assertEqual(self.client.generate_text("system", "user"), "ok")
        self.assertEqual([c.args[0] for c in call.call_args_list], list(self.client.routes["math"]))

    def test_recovers_fenced_json_for_structured_stages(self):
        fenced = '```json\n{"skills":["calculus"]}\n```'
        for text in ("\ufeff" + fenced, "Các module phù hợp:\n" + fenced + "\nHết."):
            with self.subTest(text=text), patch.object(self.client, "_gemini_request", return_value=text):
                result = self.client.request_once(self.client.gemini, "system", "user", 0, json_mode=True, stage="classify")
            self.assertEqual(result, {"skills": ["calculus"]})

    def test_prefers_structured_answer_from_backup_to_markdown_from_primary(self):
        first = "**Đáp án D.**"
        second = json.dumps({"content": "Đáp án D.", "checks": [{"claim": "Đáp án D.", "type": "unsupported"}]})
        self.client.routes["math"] = (self.client.gpt, self.client.gemini_answer)
        with (
            patch.object(self.client, "_groq_request", return_value=first) as primary,
            patch.object(self.client, "_gemini_request", return_value=second) as backup,
        ):
            result = self.client.generate_json("system", "user", stage="math")
        self.assertTrue(result["checks"])
        primary.assert_called_once()
        backup.assert_called_once()

    def test_returns_plain_answer_if_both_models_ignore_json_and_preserves_partial(self):
        model_answer = "**Câu 1: B. Câu 2: D. Câu 3: A.**"
        self.client.routes["math"] = (self.client.gpt, self.client.gemini_answer)
        with (
            patch.object(xuly_chatbot, "llm_client", self.client),
            patch.object(self.client, "_groq_request", return_value=model_answer) as primary,
            patch.object(self.client, "_gemini_request", return_value=model_answer) as backup,
            patch.object(xuly_chatbot, "review_answer", return_value=[]),
        ):
            content, report = xuly_chatbot._generate_final_answer("Đề trắc nghiệm", False, review=True)
        self.assertEqual(content, model_answer)
        self.assertEqual(report["status"], "partial")
        primary.assert_called_once()
        backup.assert_called_once()

    def test_does_not_treat_broken_json_as_plain_answer(self):
        for stage in ("math", "plan"):
            with (
                self.subTest(stage=stage),
                patch.object(self.client, "_gemini_request", return_value='```json\n{"content":\n```'),
                self.assertRaises(LLMClientError),
            ):
                self.client.request_once(self.client.gemini, "system", "user", 0, json_mode=True, stage=stage)

    def test_every_stage_switches_models_immediately_on_api_failure(self):
        for stage, models in self.client.routes.items():
            for status_code in (None, 429, 500, 503):
                with (
                    self.subTest(stage=stage, status_code=status_code),
                    patch.object(self.client, "request_once", side_effect=[
                        LLMClientError("request failed", status_code=status_code), {"ok": True},
                    ]) as call,
                ):
                    self.assertEqual(self.client.generate_json("system", "user", stage=stage), {"ok": True})
                    self.assertNotEqual(models[0].model_id, models[1].model_id)
                    self.assertEqual([item.args[0] for item in call.call_args_list], list(models))

    def test_duplicate_model_configuration_uses_distinct_fallbacks(self):
        same = "duplicate-model"
        config = {
            "GEMINI_MODEL": same,
            "GEMINI_FLASH": same,
            "GEMINI_FLASH_LITE": same,
            "GEMINI_FALLBACK_MODEL": f"models/{same}",
            "GEMINI_ANSWER_PRIMARY_MODEL": same,
            "GEMINI_ANSWER_MODEL": same,
            "GEMINI_REVIEW_MODEL": same,
            "GROQ_MODEL_GPT": same,
            "GROQ_MODEL_QWEN": same,
        }
        for gemini_key, groq_key in (("test-gemini", ""), ("test-gemini", "test-groq"), ("", "test-groq")):
            with (
                self.subTest(gemini=bool(gemini_key), groq=bool(groq_key)),
                patch.dict("os.environ", {**config, "GROQ_API_KEY": groq_key}, clear=True),
                patch("orchestrator.llm_client.load_dotenv"),
            ):
                client = LLMClient(api_key=gemini_key)
                for stage, (primary, fallback) in client.routes.items():
                    with self.subTest(stage=stage):
                        self.assertNotEqual(primary.model_id, fallback.model_id)
                        if not gemini_key:
                            self.assertEqual((primary.provider, fallback.provider), ("Groq", "Groq"))

    def test_groq_only_audio_falls_back_to_second_transcription_model(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-groq"}, clear=True), patch(
            "orchestrator.llm_client.load_dotenv",
        ):
            client = LLMClient()
        audio = types.Part.from_bytes(data=b"audio", mime_type="audio/wav")
        response = httpx.Response(503, request=httpx.Request("POST", "https://api.groq.com"))
        error = httpx.HTTPStatusError("busy", request=response.request, response=response)
        with patch.object(client, "_groq_post", side_effect=[
            error, {"text": "Tính x."},
        ]) as post:
            result = client.generate_json("system", [audio], stage="audio")
        self.assertEqual(result, {"content": "Tính x.", "clarification": ""})
        self.assertEqual([call.args[0] for call in post.call_args_list], ["audio/transcriptions"] * 2)
        self.assertEqual([call.kwargs["data"]["model"] for call in post.call_args_list], [
            "whisper-large-v3", "whisper-large-v3-turbo",
        ])

    def test_flash_38_can_be_primary_with_a_distinct_flash_lite_backup(self):
        with patch.dict("os.environ", {
            "GROQ_API_KEY": "", "GEMINI_FALLBACK_MODEL": "",
            "GEMINI_ANSWER_PRIMARY_MODEL": "", "GEMINI_ANSWER_MODEL": "",
        }):
            client = LLMClient(api_key="test-gemini", model="gemini-3.8-flash")
        self.assertEqual(tuple(model.model for model in client.routes["math"]),
                         ("gemini-3.8-flash", "gemini-3.5-flash-lite"))

    def test_model_selection_uses_backend_dotenv_names(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", {}, clear=True):
            backend = Path(directory) / "backend"
            backend.mkdir()
            (backend / ".env").write_text(
                'GEMINI_API_KEY=test-gemini\nGROQ_API_KEY=test-groq\n'
                'GEMINI_FLASH = "configured-flash"\nGEMINI_FLASH_LITE = "configured-lite"\n'
                'GROQ_MODEL_GPT=configured-gpt\nGROQ_MODEL_QWEN=configured-qwen\n',
                encoding="utf-8",
            )
            with patch("orchestrator.llm_client._BACKEND_DIR", backend):
                client = LLMClient()
        self.assertEqual(tuple(model.model for model in client.routes["classify"]),
                         ("configured-gpt", "configured-lite"))
        self.assertEqual(tuple(model.model for model in client.routes["plan"]),
                         ("configured-flash", "configured-lite"))
        for stage in ("math", "explain"):
            self.assertEqual(tuple(model.model for model in client.routes[stage]),
                             ("configured-gpt", "configured-lite"))
        self.assertEqual(tuple(model.model for model in client.routes["answer_review"]),
                         ("configured-lite", "configured-flash"))
        self.assertEqual(tuple(model.model for model in client.routes["image"]),
                         ("configured-lite", "configured-qwen"))

    def test_default_model_selection_with_both_keys(self):
        with patch.dict("os.environ", {
            "GROQ_API_KEY": "test-groq",
        }, clear=True), patch("orchestrator.llm_client.load_dotenv"):
            client = LLMClient(api_key="test-gemini")
        self.assertEqual(tuple(model.model for model in client.routes["classify"]),
                         ("openai/gpt-oss-120b", "gemini-3.5-flash-lite"))
        self.assertEqual(tuple(model.model for model in client.routes["plan"]),
                         ("gemini-3.8-flash", "gemini-3.5-flash-lite"))
        for stage in ("math", "explain"):
            self.assertEqual(tuple(model.model for model in client.routes[stage]),
                             ("openai/gpt-oss-120b", "gemini-3.5-flash-lite"))
        self.assertEqual(tuple(model.model for model in client.routes["answer_review"]),
                         ("gemini-3.5-flash-lite", "gemini-3.8-flash"))

    def test_repair_budget_carries_across_coordinate_proposals(self):
        primary, fallback = self.client.routes["repair"]
        with patch.object(self.client, "request_once", return_value={"success": True}) as call:
            with repair_attempt_budget():
                for _ in range(3):
                    self.client.generate_json("system", "proposal", stage="repair")
                with self.assertRaises(LLMClientError):
                    self.client.generate_json("system", "proposal", stage="repair")
            self.client.generate_json("system", "new solve", stage="repair")
        self.assertEqual([c.args[0] for c in call.call_args_list], [primary, primary, fallback, primary])

    def test_answer_revisions_share_generation_attempts(self):
        primary, fallback = self.client.routes["math"]
        reviewer = self.client.routes["answer_review"][0]
        first = {"content": "Đáp án A.", "checks": []}
        revised = {"content": "Đáp án B.", "checks": []}
        with (
            patch.object(xuly_chatbot, "llm_client", self.client),
            patch.object(self.client, "request_once", side_effect=[
                first, review_result(final_formula="failed"), {}, revised,
                review_result(final_formula="passed"),
            ]) as call,
        ):
            content, report = xuly_chatbot._generate_final_answer("Đề trắc nghiệm", False, review=True)

        self.assertEqual(content, revised["content"])
        self.assertEqual((report["status"], report["attempts"]), ("reviewed", 2))
        self.assertEqual([c.args[0] for c in call.call_args_list], [
            primary, reviewer, primary, fallback, reviewer,
        ])

    def test_busy_model_is_skipped_across_review_and_revision(self):
        primary, fallback = self.client.routes["math"]
        self.client.routes["answer_review"] = (primary, fallback)
        draft = {"content": "Đáp án A.", "checks": []}
        with (
            patch.object(xuly_chatbot, "llm_client", self.client),
            patch.object(self.client, "request_once", side_effect=[
                draft, LLMClientError("quota", status_code=429), review_result(final_formula="failed"),
                LLMClientError("busy", status_code=503), {"content": "Đáp án B."},
            ]) as call,
        ):
            content, report = xuly_chatbot._generate_final_answer("Đề trắc nghiệm", False, review=True)
            next_content, _ = xuly_chatbot._generate_final_answer("Đề mới", False)

        self.assertIn("thử lại sau", content)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["review"][0]["status"], "failed")
        self.assertEqual(next_content, "Đáp án B.")
        self.assertEqual([c.args[0] for c in call.call_args_list], [primary, primary, fallback, fallback, primary])

    def test_stream_reports_retry_and_uses_only_successful_models_in_reply(self):
        conversation_id = str(uuid4())
        self.addCleanup(xuly_chatbot.state_manager.delete_conversation, conversation_id)
        request = {"message": "Giải phương trình x=2", "conversation_id": conversation_id}
        plan = {"tasks": [{"operation": "answer", "input": {"question": request["message"]}}]}
        invalid_plan = {"tasks": [{"operation": "nonsense"}]}
        with patch.object(xuly_chatbot, "llm_client", self.client):
            with patch.object(
                self.client, "request_once",
                side_effect=[{"skills": []}] + [invalid_plan] * 2 + [
                    plan, {"content": "Kết quả là $x=2$.", "checks": []},
                    review_result(final_formula="passed"),
                ],
            ) as call, TestClient(app) as http:
                response = http.post("/chat/stream", json=request)
        self.assertEqual(response.status_code, 200)
        events = [json.loads(line) for line in response.text.splitlines()]
        progress = [event["data"] for event in events if event["type"] == "progress"]
        self.assertEqual([(item["stage"], item["attempt"], item["limit"]) for item in progress], [
            ("classify", 1, 1), ("plan", 1, 2), ("plan", 2, 2),
            ("plan", 1, 1), ("math", 1, 2), ("answer_review", 1, 1),
        ])
        self.assertIn("Operation 'nonsense' chưa được hỗ trợ", call.call_args_list[2].args[2])
        self.assertEqual(events[-1]["type"], "result")
        message = events[-1]["data"]["message"]
        self.assertIn("$x=2$", message["content"])
        self.assertEqual([(item["stage"], item["model"]) for item in message["llm_models"]], [
            ("classify", self.client.routes["classify"][0].model),
            ("plan", self.client.routes["plan"][1].model),
            ("math", self.client.routes["math"][0].model),
            ("answer_review", self.client.routes["answer_review"][0].model),
        ])

    def test_stream_keeps_media_error_as_terminal_event(self):
        with TestClient(app) as http:
            response = http.post("/chat/stream", json={
                "message": "", "conversation_id": "invalid-media",
                "image": {"mime_type": "image/png", "data": "???"},
            })
        self.assertEqual(
            [json.loads(line) for line in response.text.splitlines()],
            [{"type": "error", "data": {
                "status": 422, "detail": "Dữ liệu ảnh hoặc bản ghi không hợp lệ.",
            }}],
        )
