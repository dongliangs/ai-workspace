"""Evaluation denominators use explicitly reviewed runs, not HTTP success."""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Chunk = Annotated[str, Field(pattern=r"^[0-9]{1,20}:[0-9]{1,10}$")]
Count = Annotated[int, Field(ge=0, le=10000)]


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    relevant: list[Chunk] | None = Field(None, max_length=500)
    claims: Count | None = None
    supported: Count | None = None
    success: bool | None = None
    first_attempt: bool | None = None
    correct_calls: Count | None = None

    @model_validator(mode="after")
    def check_pairs(self):
        if (self.claims is None) != (self.supported is None):
            raise ValueError("请同时填写断言总数和有证据的断言数")
        if self.claims is not None and self.supported > self.claims:
            raise ValueError("有证据的断言数不能超过总数")
        if (self.success is None) != (self.first_attempt is None):
            raise ValueError("请同时标注任务结果和首次尝试")
        return self


def validate_review(run, review):
    if run["mode"] == "knowledge":
        if review.success is not None or review.correct_calls is not None:
            raise ValueError("知识库样本不接受 Agent 标注")
        if review.relevant is None and review.claims is None:
            raise ValueError("请标注相关片段或回答断言")
    elif run["mode"] == "agent":
        if review.relevant is not None or review.claims is not None:
            raise ValueError("Agent 样本不接受检索标注")
        if review.success is None:
            raise ValueError("请选择任务结果")
        if review.success and (run["limit_hit"] or run["status"] != "completed"):
            raise ValueError("未正常完成的任务不能标为成功")
        if review.correct_calls is not None and review.correct_calls > len(run["tools"]):
            raise ValueError("正确调用数超过实际调用次数")
    else:
        raise ValueError("仅支持知识库和 Agent")
    if run["status"] == "cancelled":
        raise ValueError("已取消的生成不参与评测")


def ratio(n, d):
    return {"numerator": n, "denominator": d, "value": round(n / d, 4) if d else None}


def had_error(run):
    return bool(run["retries"] or run["status"] == "error" or run["limit_hit"]
                or any(not t["ok"] for t in run["tools"]))


def evaluate(rows, k):
    rag = [r for r in rows if r["mode"] == "knowledge" and r["review"]]
    agents = [r for r in rows if r["mode"] == "agent" and r["review"]]
    hits = relevant = slots = supported = claims = 0
    for r in rag:
        review = r["review"]
        if review["relevant"] is not None:
            gold = set(review["relevant"])
            hits += len(set(r["chunks"][:k]) & gold)
            relevant += len(gold)
            slots += k
        claims += review["claims"] or 0
        supported += review["supported"] or 0
    first = [r for r in agents if r["review"]["first_attempt"]]
    errors = [r for r in agents if had_error(r)]
    calls = [r for r in agents if r["review"]["correct_calls"] is not None]
    success = lambda r: r["review"]["success"]
    return {
        "k": k, "rag_reviewed": len(rag), "agent_reviewed": len(agents),
        "recall": ratio(hits, relevant), "precision": ratio(hits, slots),
        "faithfulness": ratio(supported, claims),
        "task_success": ratio(sum(map(success, agents)), len(agents)),
        "first_success": ratio(sum(success(r) and not had_error(r) for r in first), len(first)),
        "tool_accuracy": ratio(sum(r["review"]["correct_calls"] for r in calls),
                               sum(len(r["tools"]) for r in calls)),
        "recovery": ratio(sum(map(success, errors)), len(errors)),
    }
