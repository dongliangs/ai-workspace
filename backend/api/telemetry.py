"""前端性能、业务事件与异常监控 API。"""
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, HTTPException, Query

from core.security import get_current_user
from models.user import User
from schemas.common import ApiResponse
from core.config import settings
from services.quality import Review, evaluate
from services import evaluation_store

router = APIRouter(prefix="/telemetry", tags=["telemetry"])


class TtftReport(BaseModel):
    """TTFT 上报体。

    必填字段只包含定位一次请求所需的最小集合，其余为可选诊断维度；
    extra="allow" 让前端可以先行增加新字段而不会被 422 拒绝。
    """

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    trace_id: str = Field(min_length=1, max_length=128)
    mode: str  # chat | agent | knowledge
    is_new_conversation: bool = False
    is_knowledge_bound: bool = False
    model: str | None = None
    conversation_id: int | None = None
    ttft_ms: float | None = None
    network_ttft_ms: float | None = None
    render_ttft_ms: float | None = None
    total_duration_ms: float | None = None
    chunk_count: int = 0
    error_code: str | None = None
    user_stopped: bool = False
    # 允许前端附加任意诊断字段
    extra: dict[str, Any] | None = None


class EventReport(BaseModel):
    """业务事件或前端异常上报体。"""

    model_config = ConfigDict(extra="allow")

    event_id: str = Field(min_length=1, max_length=128)
    event: str
    level: Literal["info", "warn", "error"] = "info"
    occurred_at: datetime
    release: str = "dev"
    route: str = ""
    session_id: str = ""
    user_id_hash: str | None = None
    trace_id: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


@router.post("/ttft", response_model=ApiResponse[None])
async def report_ttft(data: TtftReport, user: User = Depends(get_current_user)):
    when = _parse_timestamp(getattr(data, "request_start_at", None))
    if when is not None and not getattr(data, "is_resume", False):
        fields = {"mode", "model", "generation_id", "is_new_conversation", "is_knowledge_bound",
                  "ttft_ms", "network_ttft_ms", "render_ttft_ms", "headers_ms", "after_headers_ms",
                  "total_duration_ms", "chunk_count", "error_code", "user_stopped"}
        await evaluation_store.append(user.id, "ttft", data.trace_id, when,
                                      data.model_dump(mode="json", include=fields, exclude_none=True))
    return ApiResponse(code=0, data=None, message="ok")


@router.post("/events", response_model=ApiResponse[None])
async def report_event(data: EventReport, user: User = Depends(get_current_user)):
    when = data.occurred_at
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    await evaluation_store.append(user.id, "event", data.event_id, when, {
        "event": data.event[:128], "level": data.level, "occurred_at": when.isoformat(),
        "route": data.route.split("?")[0][:256],
        "properties": {key: value[:500] for key in ("source", "error_message")
                       if isinstance(value := data.properties.get(key), str)},
    })
    return ApiResponse(code=0, data=None, message="ok")


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _stats(values: list[float]) -> dict[str, float | int | None]:
    return {
        "count": len(values),
        "avg_ms": round(sum(values) / len(values), 2) if values else None,
        "p50_ms": round(_percentile(values, 0.5), 2) if values else None,
        "p90_ms": round(_percentile(values, 0.9), 2) if values else None,
        "p95_ms": round(_percentile(values, 0.95), 2) if values else None,
        "max_ms": round(max(values), 2) if values else None,
    }


def _parse_timestamp(value: Any) -> datetime | None:
    """解析上报时间；单条坏数据不能拖垮整个聚合接口。"""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        if not isinstance(value, str) or not value.strip():
            return None
        text = value.strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (OverflowError, OSError, TypeError, ValueError):
        return None


def _finite_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


@router.get("/summary", response_model=ApiResponse[dict[str, Any]])
async def get_telemetry_summary(
    window_minutes: int = Query(default=1440, ge=5, le=10080),
    user: User = Depends(get_current_user),
):
    """按已登录用户和时间窗口读取持久化评测数据。"""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
    records = await evaluation_store.read_window(user.id, cutoff)
    ttft_rows, event_rows, own = records["ttft"], records["event"], records["run"]

    def values(field: str, rows=ttft_rows) -> list[float]:
        result = []
        for row in rows:
            if row.get("error_code") or row.get("user_stopped"):
                continue
            if (value := _finite_float(row.get(field))) is not None and value >= 0:
                result.append(value)
        return result

    stopped = sum(1 for row in ttft_rows if row.get("user_stopped"))
    errors = sum(
        1
        for row in ttft_rows
        if row.get("error_code") and not row.get("user_stopped")
    )
    completed = sum(
        1
        for row in ttft_rows
        if not row.get("error_code") and not row.get("user_stopped")
    )
    total = len(ttft_rows)

    by_mode = []
    for mode in sorted({str(row.get("mode", "unknown")) for row in ttft_rows}):
        rows = [row for row in ttft_rows if row.get("mode") == mode]
        mode_values = values("ttft_ms", rows)
        by_mode.append(
            {
                "mode": mode,
                **_stats(mode_values),
                "headers": _stats(values("headers_ms", rows)),
                "after_headers": _stats(values("after_headers_ms", rows)),
                "render": _stats(values("render_ttft_ms", rows)),
                "duration": _stats(values("total_duration_ms", rows)),
                "errors": sum(
                    1
                    for row in rows
                    if row.get("error_code") and not row.get("user_stopped")
                ),
                "stopped": sum(1 for row in rows if row.get("user_stopped")),
            }
        )

    event_counts = Counter(
        (str(row.get("event", "unknown")), str(row.get("level", "info")))
        for row in event_rows
    )
    recent_errors = [
        {
            "occurred_at": row.get("occurred_at"),
            "event": row.get("event", "unknown"),
            "message": row.get("properties", {}).get(
                "error_message",
                row.get("event", "unknown"),
            ),
            "route": row.get("route", ""),
            "source": row.get("properties", {}).get("source", "unknown"),
        }
        for row in reversed(event_rows)
        if row.get("level") == "error"
    ][:20]

    stages = []
    for mode in ("chat", "knowledge", "agent"):
        group = [r for r in own if r["mode"] == mode]
        finished = [r for r in group if r["status"] == "completed"]
        inp, out = values("input_tokens", group), values("output_tokens", group)
        stages.append({
            "mode": mode, "count": len(group),
            "retrieval": _stats(values("retrieval_ms", finished)),
            "first_output": _stats(values("model_first_ms", finished)),
            "first_text": _stats(values("first_text_ms", finished)),
            "tool": _stats(values("tool_ms", [r for r in finished if r["tools"]])),
            "single_frame": sum(r["text_frames"] == 1 for r in finished),
            "violations": sum(r["violations"] for r in group),
            "calls": sum(r["calls"] for r in group),
            "reported_calls": sum(r["reported_calls"] for r in group),
            "input_tokens": sum(inp) if inp else None,
            "output_tokens": sum(out) if out else None,
        })
    return ApiResponse(
        code=0,
        data={
            "quality": evaluate(own, settings.retrieval_top_k),
            "stages": stages,
            "samples": [r
                        for r in reversed(own) if r["mode"] in {"agent", "knowledge"}
                        and r["status"] != "cancelled"][:50],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "window_minutes": window_minutes,
            "total_requests": total,
            "completed_requests": completed,
            "error_requests": errors,
            "stopped_requests": stopped,
            "success_rate": round(completed / total, 4) if total else 0,
            "ttft": _stats(values("ttft_ms")),
            "network_ttft": _stats(values("network_ttft_ms")),
            "render_ttft": _stats(values("render_ttft_ms")),
            "by_mode": by_mode,
            "events": [
                {"event": event, "level": level, "count": count}
                for (event, level), count in event_counts.most_common(30)
            ],
            "recent_errors": recent_errors,
        },
        message="ok",
    )


@router.post("/samples/{generation_id}/review", response_model=ApiResponse[None])
async def review_sample(generation_id: str, data: Review, user: User = Depends(get_current_user)):
    try:
        if not await evaluation_store.save_review(user.id, generation_id, data):
            raise HTTPException(404, "样本不存在或已经过期")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(code=0, data=None, message="已更新标注")
