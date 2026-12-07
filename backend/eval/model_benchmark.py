"""Evaluate configured models against common, synthetic math-tutor cases."""

import argparse
import json
import math
import re
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path

from google.genai import types

from controller.answer_review import _REVIEW_PROMPT, _validate_review
from controller.final_answer_prompt import (
    ANSWER_VALIDATION_INSTRUCTIONS,
    CONCISE_ANSWER_SYSTEM_PROMPT,
    RESPONSE_STRATEGY_INSTRUCTIONS,
    build_final_answer_user_prompt,
)
from controller.xuly_chatbot import (
    _LLM_CHECKER_SYSTEM_PROMPT,
    _REPAIR_OUTPUT_INSTRUCTION,
    _validate_answer_output,
    _validate_checker_output,
    _validate_repair_output,
)
from geometry_validator.constraint_dispatcher import ConstraintDispatcher
from math_engine.answer_validation import validate_claims
from orchestrator.llm_client import LLMClient, LLMClientError, Model
from orchestrator.orchestrator import ALLOWED_OPERATIONS, ensure_answer_task, validate_plan
from orchestrator.planning_skills import (
    CALCULATION_SKILLS, CLASSIFIER_PROMPT, build_planner_prompt, validate_skill_selection,
)
from orchestrator.prompt import build_orchestrator_user_prompt
from router.chatbot import MEDIA_JSON_INSTRUCTION, MEDIA_PROMPTS, validate_media_output

ROOT = Path(__file__).resolve().parent
CASES = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
ANSWER_PROMPT = CONCISE_ANSWER_SYSTEM_PROMPT + RESPONSE_STRATEGY_INSTRUCTIONS + ANSWER_VALIDATION_INSTRUCTIONS
DISPATCHER = ConstraintDispatcher()


def encode(data):
    return json.dumps(data, ensure_ascii=False)


def request_for(stage, case):
    question = case.get("question", "")
    if stage == "classify":
        return CLASSIFIER_PROMPT, build_orchestrator_user_prompt(question), 0
    if stage == "plan":
        return build_planner_prompt(case["skills"], ALLOWED_OPERATIONS), build_orchestrator_user_prompt(question), 0.2
    if stage in ("math", "explain"):
        prompt = build_final_answer_user_prompt(
            "after_drawing" if stage == "explain" else "math_only",
            question, points=case.get("points"), objects=case.get("objects"),
            response_mode="concise", needs_symbolic_compute=case.get("compute", True),
        )
        return ANSWER_PROMPT, prompt, 0.3
    if stage == "answer_review":
        return _REVIEW_PROMPT, encode({"problem_context": question, "answer": case["answer"]}), 0
    if stage == "check":
        return _LLM_CHECKER_SYSTEM_PROMPT, encode({
            "task": "evaluate_geometry_constraint",
            "constraint": case["constraint"],
            "coordinates": case["coordinates"],
        }), 0
    if stage == "repair":
        editable = set(case["editable"])
        locked = sorted(set(case["coordinates"]) - editable)
        context = {
            "mode": "repair", "attempt": 1, "max_attempts": 3,
            "current_coordinates": case["coordinates"],
            "constraints": [case["constraint"]], "failed_constraints": [{"constraint": case["constraint"]}],
            "locked_points": locked, "editable_points": case["editable"], "related_editable_points": case["editable"],
            "coordinate_control": {
                name: {"fixed": name in locked, "editable": name in editable}
                for name in case["coordinates"]
            },
        }
        return _REPAIR_OUTPUT_INSTRUCTION, "Chế độ REPAIR. Dữ liệu để tìm tọa độ sửa.\n" + encode(context), 0.4
    fixture = ROOT / "fixtures" / case["file"]
    mime = {"image": "image/png", "audio": "audio/wav"}[stage]
    return MEDIA_PROMPTS[stage] + MEDIA_JSON_INSTRUCTION, [
        types.Part.from_text(text="Hãy đọc tệp đính kèm."),
        types.Part.from_bytes(data=fixture.read_bytes(), mime_type=mime),
    ], 0


def score_patterns(content, patterns):
    normalized = re.sub(r"\\[,;:!]", " ", content)
    normalized = re.sub(r"\\(?:text|mathrm|textrm)\s*\{([^{}]*)\}", r"\1", normalized)
    return [pattern for pattern in patterns if re.search(pattern, normalized, re.IGNORECASE) is None]


def score(stage, case, response):
    """Return reasons for a failed case. Invalid schemas raise ValueError."""
    if stage == "classify":
        actual = set(validate_skill_selection(response))
        expected = set(case["skills"])
        return [f"Thiếu skill {item}" for item in sorted(expected - actual)] + [
            f"Thừa skill {item}" for item in sorted(actual - expected - set(case.get("allow", [])))
        ]
    if stage == "plan":
        plan = validate_plan(ensure_answer_task(response, case["question"]), user_message=case["question"])
        expected = Counter(case["operations"])
        actual = Counter(task["operation"] for task in plan["tasks"])
        issues = []
        if expected != actual or plan["ambiguous"]:
            issues.append(f"Thao tác dự kiến {dict(expected)}, nhận {dict(actual)}")
        if case.get("compute") and not plan["needs_symbolic_compute"]:
            issues.append("Thiếu yêu cầu tính toán")
        for task in plan["tasks"]:
            if (task["operation"] == "answer" and plan["needs_symbolic_compute"]
                    and CALCULATION_SKILLS.intersection(case["skills"]) and "math_context" not in task["input"]):
                issues.append("Task lời giải thiếu math_context")
            for key, value in case.get("inputs", {}).get(task["operation"], {}).items():
                if task["input"].get(key) != value:
                    issues.append(f"Sai {task['operation']}.{key}")
        return issues
    if stage in ("math", "explain"):
        content = _validate_answer_output(response)["content"]
        checks = validate_claims(content, response.get("checks", []))
        issues = [f"Thiếu kết quả hoặc đơn vị khớp {item}" for item in score_patterns(content, case["patterns"])]
        if any(item["status"] == "failed" for item in checks):
            issues.append("Có phép kiểm định Python bị bác bỏ")
        if case.get("compute", True) and not any(item["status"] == "verified" for item in checks):
            issues.append("Thiếu ít nhất một phép kiểm định Python đạt")
        return issues
    if stage == "answer_review":
        actual = {key for key, value in _validate_review(response).items() if value["status"] == "failed"}
        expected = set(case["failed"])
        return [f"Bỏ sót {key}" for key in sorted(expected - actual)] + [
            f"Báo sai {key}" for key in sorted(actual - expected - set(case.get("allow", [])))
        ]
    if stage == "check":
        return [] if _validate_checker_output(response)["status"] == case["status"] else ["Sai trạng thái ràng buộc"]
    if stage == "repair":
        proposal = _validate_repair_output(response)
        if not case["editable"]:
            return [] if not proposal["success"] else ["Phải từ chối sửa điểm đã khóa"]
        if not proposal["success"]:
            return ["Thiếu phương án sửa"]
        changes = proposal["coordinates"]
        original = case["coordinates"]
        invalid = any(
            name not in case["editable"] or not isinstance(point, list)
            or len(point) != len(original[name]) or any(
                type(value) not in (int, float) or abs(value) > 1e9 or not math.isfinite(value) for value in point
            )
            for name, point in changes.items()
        )
        if invalid:
            return ["Đổi điểm bị khóa hoặc dùng tọa độ không hợp lệ"]
        result = DISPATCHER.validate(case["constraint"], original | changes, allow_llm=False)
        return [] if result["status"] == "verified" else ["Tọa độ sửa vẫn vi phạm ràng buộc"]
    output = validate_media_output(response)
    return [f"Thiếu dữ kiện khớp {item}" for item in score_patterns(output.get("content", ""), case["patterns"])]


@dataclass
class Result:
    stage: str
    provider: str
    model: str
    case: str
    repeat: int
    status: str
    seconds: float | None
    tokens: dict
    details: list[str]
    http_status: int | None = None
    response: dict | None = None


def measure(client, model, stage, case, repeat):
    if not (client.api_key if model.provider == "Gemini" else client.groq_key):
        return Result(stage, model.provider, model.model, case["id"], repeat, "missing_key", None, {}, [])
    system, user, temperature = request_for(stage, case)
    tokens = {}
    start = time.perf_counter()
    try:
        response = client.request_once(
            model, system, user, temperature, json_mode=True, stage=stage, on_usage=tokens.update,
        )
    except LLMClientError as exc:
        cause = type(exc.__cause__).__name__
        status = "invalid" if isinstance(exc.__cause__, ValueError) and not exc.status_code else "api_error"
        return Result(stage, model.provider, model.model, case["id"], repeat, status,
                      time.perf_counter() - start, tokens, [cause], exc.status_code)
    elapsed = time.perf_counter() - start
    try:
        issues = score(stage, case, response)
    except (ValueError, TypeError, KeyError) as exc:
        return Result(stage, model.provider, model.model, case["id"], repeat,
                      "invalid", elapsed, tokens, [str(exc)], response=response)
    return Result(stage, model.provider, model.model, case["id"], repeat,
                  "wrong" if issues else "pass", elapsed, tokens, issues, response=response)


def candidates(client, stage, routed):
    default = client.routes[stage]
    if routed:
        return default
    gemini = tuple(model for model in (*default, *client.routes["plan"], *client.routes["answer_review"])
                   if model.provider == "Gemini")
    groq = {
        "image": (client.qwen,),
        "audio": (client.whisper,),
    }.get(stage, (client.gpt, client.qwen, Model("Groq", "openai/gpt-oss-20b")))
    return tuple(dict.fromkeys((*default, *gemini, *groq)))


def summarize(results):
    summary = {}
    for stage in dict.fromkeys(row.stage for row in results):
        models = {}
        for row in results:
            if row.stage == stage:
                models.setdefault((row.provider, row.model), []).append(row)
        stats = []
        for (provider, model), rows in models.items():
            counts = Counter(row.status for row in rows)
            succeeded = sorted(row.seconds for row in rows if row.status in {"pass", "wrong"})
            measured = [row.tokens["total"] for row in rows if row.tokens.get("total") is not None]
            stats.append({
                "provider": provider, "model": model, "cases": len(rows), "status": dict(counts),
                "http_errors": dict(Counter(row.http_status for row in rows if row.http_status is not None)),
                "pass_rate": counts["pass"] / len(rows),
                "p50_seconds": statistics.median(succeeded) if succeeded else None,
                "p95_seconds": succeeded[math.ceil(0.95 * len(succeeded)) - 1] if succeeded else None,
                "median_total_tokens": statistics.median(measured) if measured else None,
                "responses_with_usage": len(measured),
            })
        stats.sort(key=lambda item: (
            -item["pass_rate"],
            item["p50_seconds"] if item["p50_seconds"] is not None else math.inf,
            item["median_total_tokens"] if item["median_total_tokens"] is not None else math.inf,
        ))
        summary[stage] = stats
    return summary


def evaluate(stages, repeats, smoke, routed, jobs, interval, save):
    client = LLMClient()

    def run_pair(stage, model):
        pair_client = LLMClient()
        cases = CASES[stage][:1] if smoke else CASES[stage]
        rows = []
        for repeat in range(1, repeats + 1):
            for case in cases:
                if rows and interval:
                    time.sleep(interval)
                rows.append(measure(pair_client, model, stage, case, repeat))
        return rows

    results = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [
            pool.submit(run_pair, stage, model)
            for stage in stages for model in candidates(client, stage, routed)
        ]
        for future in as_completed(futures):
            rows = future.result()
            results.extend(rows)
            for row in rows:
                print(encode(asdict(row)), flush=True)
            if save:
                save.write_text(json.dumps({
                    "smoke": smoke, "repeats": repeats, "jobs": jobs, "interval_seconds": interval,
                    "routed_only": routed,
                    "results": [asdict(row) for row in results], "ranking": summarize(results),
                }, ensure_ascii=False, indent=2), encoding="utf-8")
    return summarize(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=CASES, nargs="+", default=list(CASES))
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--interval", type=float, default=0, help="Seconds between requests for each model and stage.")
    parser.add_argument("--smoke", action="store_true", help="One case per stage for a live smoke test.")
    parser.add_argument("--routed-only", action="store_true", help="Only evaluate the current primary and fallback.")
    parser.add_argument("--output", type=Path, help="Write a JSON report after each model and stage finish.")
    parser.add_argument("--dry-run", action="store_true", help="Validate files and patterns without API calls.")
    args = parser.parse_args()
    if min(args.repeat, args.jobs) < 1:
        parser.error("--repeat and --jobs must be positive.")
    if args.interval < 0 or not math.isfinite(args.interval):
        parser.error("--interval must be nonnegative and finite.")
    if args.dry_run:
        for stage in args.stage:
            for case in CASES[stage]:
                request_for(stage, case)
                for pattern in case.get("patterns", []):
                    re.compile(pattern)
        print(encode({stage: len(CASES[stage]) for stage in args.stage}))
        return
    print(encode({"ranking": evaluate(
        args.stage, args.repeat, args.smoke, args.routed_only, args.jobs, args.interval, args.output,
    )}))


if __name__ == "__main__":
    main()
