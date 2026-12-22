"""Deterministic grading with explicit denominators and per-case diagnostics."""
import json
import math
import re
import unicodedata
from decimal import Decimal

from benchmarking.datasets import AgentCase, RagCase, ToolStep
from services.quality import ratio


def _normalize(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


def _answer_equal(actual, expected: str) -> bool:
    if type(actual) not in (str, int, float):
        return False
    lhs, rhs = _normalize(str(actual)), _normalize(expected)
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", lhs) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", rhs):
        return Decimal(lhs) == Decimal(rhs)
    return lhs == rhs


def _parse(raw: str) -> dict:
    text = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    try:
        value = json.loads(fenced[1] if fenced else text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def score_rag(case: RagCase, retrieved: list[int], raw: str, k: int) -> dict:
    parsed = _parse(raw)
    retrieved = retrieved[:k]
    relevant = set(case.relevant)
    hits = sum(doc in relevant for doc in set(retrieved))
    first_hit = next((i for i, doc in enumerate(retrieved, 1) if doc in relevant), None)
    citations = parsed.get("citations")
    structured = (type(parsed.get("abstain")) is bool
                  and type(parsed.get("answer")) in (str, int, float)
                  and isinstance(citations, list)
                  and all(type(index) is int for index in citations))
    citations = list(dict.fromkeys(citations)) if structured else []
    supported = [retrieved[index - 1] for index in citations
                 if 1 <= index <= len(retrieved) and retrieved[index - 1] in relevant]
    correct = structured and not parsed["abstain"] and any(
        _answer_equal(parsed["answer"], expected) for expected in case.answers
    )
    abstained = structured and parsed["abstain"] and not citations and parsed["answer"] == ""
    grounded = correct and set(supported) == relevant and len(supported) == len(citations)
    passed = grounded if relevant else abstained
    metrics = {
        "recall_at_k": ratio(hits, len(relevant)),
        "precision_at_k": ratio(hits, k if relevant else 0),
        "mrr_at_k": ratio(1 / first_hit if first_hit else 0, int(bool(relevant))),
        "answer_accuracy": ratio(int(correct), int(bool(relevant))),
        "citation_precision": ratio(len(supported), len(citations) if relevant else 0),
        "grounded_answer": ratio(int(grounded), int(bool(relevant))),
        "abstention_accuracy": ratio(int(abstained), int(not relevant)),
    }
    return {
        "status": "passed" if passed else "failed", "metrics": metrics,
        "expected": {"answers": case.answers, "relevant": case.relevant},
        "actual": {"answer": raw, "retrieved": retrieved, "cited_relevant": supported},
    }


def _matches(call: dict, step: ToolStep) -> bool:
    if call.get("name") != step.name or call.get("status") != "success":
        return False
    args = call.get("arguments", {})
    if set(args) != set(step.arguments) or not all(
        isinstance(args[key], str) and _normalize(args[key]) == _normalize(wanted)
        for key, wanted in step.arguments.items()
    ):
        return False
    result = call.get("result")
    if not isinstance(result, dict):
        return False
    for key, wanted in step.output.items():
        actual = result.get(key)
        if type(wanted) is bool:
            if actual is not wanted:
                return False
        elif type(actual) not in (int, float) or not math.isclose(actual, wanted, abs_tol=1e-9):
            return False
    return step.document_id is None or any(
        row.get("document_id") == step.document_id for row in result.get("fragments", [])
    )


def score_agent(case: AgentCase, calls: list[dict], raw: str, *, limit_hit: bool = False) -> dict:
    matched = 0
    judged = []
    for call in calls:
        correct = matched < len(case.steps) and _matches(call, case.steps[matched])
        judged.append({**call, "matches_expected_step": correct})
        matched += int(correct)

    success = not limit_hit and _answer_equal(_parse(raw).get("answer"), case.answer)
    clean = matched == len(case.steps) == len(calls)
    return {
        "status": "passed" if success and clean else "failed",
        "metrics": {
            "task_success": ratio(int(success), 1),
            "tool_precision": ratio(matched, len(calls)),
            "tool_recall": ratio(matched, len(case.steps)),
            "clean_trace": ratio(int(clean), 1),
        },
        "expected": {
            "answer": case.answer,
            "steps": [{"name": step.name, "arguments": step.arguments, "result": step.output,
                       "document_id": step.document_id} for step in case.steps],
        },
        "actual": {"answer": raw, "calls": judged, "limit_hit": limit_hit},
    }


def summarize(mode: str, cases: list[dict]) -> dict:
    names = {
        "rag": ("recall_at_k", "precision_at_k", "mrr_at_k", "answer_accuracy",
                "citation_precision", "grounded_answer", "abstention_accuracy"),
        "agent": ("task_success", "tool_precision", "tool_recall", "clean_trace"),
    }[mode]
    passed = sum(case["status"] == "passed" for case in cases)
    errors = sum(case["status"] == "error" for case in cases)
    metrics = {"case_pass_rate": ratio(passed, len(cases))}
    for name in names:
        samples = [case["metrics"][name] for case in cases if name in case["metrics"]]
        metrics[name] = ratio(sum(item["numerator"] for item in samples),
                              sum(item["denominator"] for item in samples))
    return {"processed": len(cases), "passed": passed, "failed": len(cases) - passed - errors,
            "errors": errors, "metrics": metrics}
