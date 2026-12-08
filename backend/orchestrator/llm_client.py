"""Provider adapters and retry policy for all chat LLM calls."""

import base64
import json
import os
import re
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx
from dotenv import load_dotenv

PRIMARY_ATTEMPTS = 2
FALLBACK_ATTEMPTS = 1
DEFAULT_COMPLETION_TOKENS = 4096
ANSWER_COMPLETION_TOKENS = 8192
GEMINI_FLASH = "gemini-3.8-flash"
GEMINI_FLASH_LITE = "gemini-3.5-flash-lite"
GROQ_GPT = "openai/gpt-oss-120b"
GROQ_QWEN = "qwen/qwen3.8-27b"
_BACKEND_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Model:
    provider: str
    model: str

    @property
    def model_id(self) -> str:
        return self.model.strip().casefold().removeprefix("models/")


class LLMClientError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code

    @property
    def rate_limited(self) -> bool:
        return self.status_code == 429 or getattr(self.__cause__, "code", None) == 429


@dataclass
class LLMTrace:
    on_progress: Callable | None
    models: list[dict]


@dataclass
class _AnswerAttempts:
    generation: list[int] = field(default_factory=lambda: [0, 0])
    busy_models: dict[Model, LLMClientError] = field(default_factory=dict)


_trace = ContextVar("llm_trace", default=None)
_repair_attempts = ContextVar("repair_attempts", default=None)
_answer_attempts = ContextVar("answer_attempts", default=None)


@contextmanager
def answer_attempt_budget():
    """Share generation limits and overloaded models across revisions of one answer."""
    token = _answer_attempts.set(_AnswerAttempts())
    try:
        yield
    finally:
        _answer_attempts.reset(token)


@contextmanager
def repair_attempt_budget():
    """Share the retry limits across coordinate proposals for one geometry solve."""
    token = _repair_attempts.set([0, 0])
    try:
        yield
    finally:
        _repair_attempts.reset(token)


@contextmanager
def trace_llm(on_progress=None):
    trace = LLMTrace(on_progress, [])
    token = _trace.set(trace)
    try:
        yield trace
    finally:
        _trace.reset(token)


def _report(model: Model, stage: str, **progress):
    trace = _trace.get()
    if trace is None:
        return
    info = {"stage": stage, **asdict(model)}
    if progress:
        if trace.on_progress:
            trace.on_progress({**info, **progress})
    elif info not in trace.models:
        trace.models.append(info)


def _parse_object(text: str) -> dict:
    text = text.strip().lstrip("\ufeff").strip()
    if not text.startswith(("{", "[")):
        fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n?```", text, re.I | re.S)
        if fenced:
            text = fenced[1]
        else:
            blocks = re.findall(r"(?m)^[ \t]*```json[ \t]*\r?\n([\s\S]*?)^[ \t]*```[ \t]*$", text, re.I)
            if len(blocks) == 1:
                text = blocks[0]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("JSON trả về phải là một object.")
    return data


class LLMClient:
    def __init__(self, api_key=None, model=None, client=None):
        load_dotenv(_BACKEND_DIR / ".env")
        load_dotenv(_BACKEND_DIR.parent / ".env")
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.groq_key = os.getenv("GROQ_API_KEY")
        flash = os.getenv("GEMINI_FLASH") or GEMINI_FLASH
        flash_lite = os.getenv("GEMINI_FLASH_LITE") or GEMINI_FLASH_LITE
        self.model = model or os.getenv("GEMINI_MODEL") or flash
        self.groq_base = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
        self._client = client
        self.gemini = Model("Gemini", self.model)
        fallback_name = flash_lite if self.model != flash_lite else flash
        self.gemini_backup = Model("Gemini", os.getenv("GEMINI_FALLBACK_MODEL") or fallback_name)
        answer_primary = Model(
            "Gemini", os.getenv("GEMINI_ANSWER_PRIMARY_MODEL") or self.model,
        )
        answer_fallback = self.gemini_backup if answer_primary == self.gemini else self.gemini
        self.gemini_answer = Model("Gemini", os.getenv("GEMINI_ANSWER_MODEL") or answer_fallback.model)
        gemini_review = Model("Gemini", os.getenv("GEMINI_REVIEW_MODEL") or flash_lite)
        self.gpt = Model("Groq", os.getenv("GROQ_MODEL_GPT") or GROQ_GPT)
        groq_classifier = Model("Groq", os.getenv("GROQ_CLASSIFY_MODEL") or self.gpt.model)
        self.qwen = Model("Groq", os.getenv("GROQ_MODEL_QWEN") or GROQ_QWEN)
        self.whisper = Model("Groq", "whisper-large-v3")
        gemini_alternatives = tuple(
            Model("Gemini", name) for name in (flash_lite, flash, GEMINI_FLASH_LITE, GEMINI_FLASH)
        )
        thinking = self._distinct_pair(self.gemini, self.gemini_backup, *gemini_alternatives)
        answers = self._distinct_pair(
            self.gpt if self.groq_key else answer_primary, self.gemini_answer, *gemini_alternatives,
        )
        reviews = self._distinct_pair(gemini_review, self.gemini, *gemini_alternatives)
        classify = thinking
        geometry = audio = thinking
        vision_alternatives = (Model("Groq", GROQ_QWEN), Model("Groq", "meta-models/muse-spark-open"))
        image = reviews
        if self.groq_key:
            classify = self._distinct_pair(groq_classifier, thinking[1], *gemini_alternatives)
            image = self._distinct_pair(reviews[0], self.qwen, *vision_alternatives)
        if not (self.api_key or self._client) and self.groq_key:
            groq_alternatives = (Model("Groq", GROQ_QWEN), Model("Groq", GROQ_GPT))
            thinking = answers = reviews = geometry = self._distinct_pair(self.gpt, self.qwen, *groq_alternatives)
            classify = self._distinct_pair(groq_classifier, self.gpt, thinking[1], *groq_alternatives)
            image = self._distinct_pair(self.qwen, *vision_alternatives)
            audio = (self.whisper, Model("Groq", "whisper-large-v3-turbo"))
        self.routes = {
            "classify": classify,
            "plan": thinking,
            "answer_review": reviews,
            "math": answers,
            "explain": answers,
            "check": geometry,
            "repair": geometry,
            "image": image,
            "audio": audio,
        }

    @staticmethod
    def _distinct_pair(primary: Model, *alternatives: Model) -> tuple[Model, Model]:
        fallback = next(model for model in alternatives if model.model_id != primary.model_id)
        return primary, fallback

    def _gemini_request(self, model, system_prompt, user_prompt, temperature, json_mode, on_usage=None):
        if self._client is None:
            from google import genai
            from google.genai import types

            self._client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(
                    timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        config = {"system_instruction": system_prompt, "temperature": temperature}
        if json_mode:
            config["response_mime_type"] = "application/json"
        response = self._client.models.generate_content(
            model=model.model, contents=user_prompt, config=config,
        )
        if on_usage and (usage := response.usage_metadata) is not None:
            on_usage({
                "input": usage.prompt_token_count,
                "output": usage.candidates_token_count,
                "thinking": usage.thoughts_token_count,
                "total": usage.total_token_count,
            })
        return response.text

    def _groq_post(self, path, **payload):
        response = httpx.post(
            f"{self.groq_base}/{path}",
            headers={"Authorization": f"Bearer {self.groq_key}"},
            timeout=30.0,
            **payload,
        )
        response.raise_for_status()
        return response.json()

    def _groq_request(self, model, system_prompt, user_prompt, temperature, json_mode, stage, on_usage=None):
        if stage == "audio" or model == self.whisper:
            audio = next(part.inline_data for part in user_prompt if part.inline_data)
            extension = audio.mime_type.split("/")[-1]
            return self._groq_post(
                "audio/transcriptions",
                data={"model": model.model, "language": "vi", "temperature": "0"},
                files={"file": (f"recording.{extension}", audio.data, audio.mime_type)},
            ).get("text")

        content = user_prompt
        if isinstance(user_prompt, list):
            content = []
            for part in user_prompt:
                if part.inline_data:
                    blob = part.inline_data
                    encoded = base64.b64encode(blob.data).decode("ascii")
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:{blob.mime_type};base64,{encoded}"},
                    })
                elif part.text:
                    content.append({"type": "text", "text": part.text})
        is_final_answer = stage in {"math", "explain"}
        payload = {
            "model": model.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            "temperature": temperature,
            "max_completion_tokens": ANSWER_COMPLETION_TOKENS if is_final_answer else DEFAULT_COMPLETION_TOKENS,
        }
        if model.model.startswith("openai/gpt-oss-"):
            payload["include_reasoning"] = False
        else:
            payload["reasoning_format"] = "hidden"
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if model == self.qwen or model.model_id == GROQ_QWEN:
            payload["reasoning_effort"] = "none" if isinstance(user_prompt, list) else "low"
            if isinstance(user_prompt, list):
                payload["max_completion_tokens"] = 900
        elif json_mode and not is_final_answer:
            payload["reasoning_effort"] = "low"
        result = self._groq_post("chat/completions", json=payload)
        if on_usage and (usage := result.get("usage")):
            on_usage({
                "input": usage.get("prompt_tokens"),
                "output": usage.get("completion_tokens"),
                "thinking": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                "total": usage.get("total_tokens"),
            })
        choice = result["choices"][0]
        if choice["finish_reason"] == "length":
            raise ValueError("Đã đạt giới hạn token đầu ra.")
        return choice["message"]["content"]

    def request_once(self, model, system_prompt, user_prompt, temperature, *, json_mode=False,
                     stage=None, on_usage=None):
        """Run exactly one call, shared by production routing and the live evaluation."""
        try:
            if model.provider == "Groq":
                text = self._groq_request(
                    model, system_prompt, user_prompt, temperature, json_mode, stage, on_usage,
                )
            else:
                text = self._gemini_request(model, system_prompt, user_prompt, temperature, json_mode, on_usage)
            if not text or not text.strip():
                raise ValueError("LLM trả về nội dung rỗng.")
            if not json_mode:
                return text.strip()
            if model.provider == "Groq" and (stage == "audio" or model == self.whisper):
                return {"content": text.strip(), "clarification": ""}
            try:
                return _parse_object(text)
            except json.JSONDecodeError:
                plain = text.strip().lstrip("\ufeff").strip()
                markdown = re.fullmatch(r"```(?:markdown|md)[ \t]*\r?\n(.*?)\r?\n?```", plain, re.I | re.S)
                if markdown:
                    plain = markdown[1].strip()
                if (stage in {"math", "explain"} and plain
                        and not plain.startswith(("{", "[", '"', "<", "```"))
                        and not re.search(r'(?m)^\s*\{\s*"', plain)):
                    return {"content": plain, "checks": [], "_plain_answer": True}
                raise
        except Exception as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else getattr(exc, "code", None)
            reason = f"HTTP {status}" if status else type(exc).__name__
            raise LLMClientError(f"{model.model} chưa trả kết quả hợp lệ ({reason}).", status_code=status) from exc

    def _generate(self, stage, system_prompt, user_prompt, temperature, *,
                  json_mode, validate=None, groq_system_prompt=None):
        errors = []
        answer_attempts = _answer_attempts.get() if stage in {"math", "explain", "answer_review"} else None
        budget = _repair_attempts.get() if stage == "repair" else None
        if answer_attempts is not None and stage != "answer_review":
            budget = answer_attempts.generation
        if budget is None:
            budget = [0, 0]
        limits = (1, 1) if stage in {"classify", "answer_review"} else (
            PRIMARY_ATTEMPTS, FALLBACK_ATTEMPTS,
        )
        plan_feedback = ""
        plain_answer = None
        for index, (model, limit) in enumerate(zip(self.routes[stage], limits)):
            key = self.groq_key if model.provider == "Groq" else self.api_key
            if not key and (model.provider == "Groq" or self._client is None):
                continue
            if answer_attempts is not None and model in answer_attempts.busy_models:
                errors.append(answer_attempts.busy_models[model])
                continue
            prompt = (groq_system_prompt or system_prompt) if model.provider == "Groq" else system_prompt
            while budget[index] < limit:
                budget[index] += 1
                attempt = budget[index]
                _report(model, stage, attempt=attempt, limit=limit)
                request_prompt = user_prompt + plan_feedback if plan_feedback else user_prompt
                try:
                    result = self.request_once(
                        model, prompt, request_prompt, temperature,
                        json_mode=json_mode, stage=stage,
                    )
                except LLMClientError as exc:
                    errors.append(exc)
                    if answer_attempts is not None and (exc.rate_limited or exc.status_code == 503):
                        answer_attempts.busy_models[model] = exc
                    budget[index] = limit
                    break
                if validate:
                    try:
                        result = validate(result)
                    except ValueError as exc:
                        errors.append(exc)
                        if stage == "plan":
                            plan_feedback = (
                                "\n\nBản kế hoạch trước bị backend từ chối. Hãy sửa lỗi sau "
                                "và trả lại toàn bộ JSON của plan:\n"
                                + json.dumps(str(exc)[:800], ensure_ascii=False)
                            )
                            continue
                        break
                if json_mode and stage in {"math", "explain"} and result.get("_plain_answer"):
                    if plain_answer is None:
                        plain_answer = (model, result)
                    break
                _report(model, stage)
                return result

        if plain_answer:
            model, result = plain_answer
            _report(model, stage)
            return result
        invalid = [error for error in errors if isinstance(error, ValueError)]
        if invalid:
            raise invalid[-1]
        if errors:
            retryable = [error for error in errors if error.status_code not in {400, 401, 403, 404, 413, 422}]
            if retryable and all(error.rate_limited for error in retryable):
                raise LLMClientError("Các model đang chạm hạn mức.", status_code=429) from errors[-1]
            if answer_attempts is not None and retryable and all(
                error.rate_limited or error.status_code == 503 for error in retryable
            ):
                raise LLMClientError("Các model AI đang quá tải. Hãy thử lại sau.", status_code=503) from errors[-1]
            raise LLMClientError("Các model chưa xử lý được yêu cầu.") from errors[-1]
        raise LLMClientError("Không có model được cấu hình hoặc đã hết số lần thử.")

    def generate_json(self, system_prompt, user_prompt, temperature=0.2, *, stage="plan",
                      validate=None, groq_system_prompt=None):
        return self._generate(
            stage, system_prompt, user_prompt, temperature, json_mode=True,
            validate=validate, groq_system_prompt=groq_system_prompt,
        )

    def generate_text(self, system_prompt, user_prompt, temperature=0.3, *, stage="math", groq_system_prompt=None):
        return self._generate(
            stage, system_prompt, user_prompt, temperature, json_mode=False,
            groq_system_prompt=groq_system_prompt,
        )
