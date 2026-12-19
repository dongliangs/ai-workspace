"""前端性能、业务事件与异常监控 API。"""
import math
import logging
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, Query

from core.security import get_current_user
from models.user import User
from schemas.common import ApiResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telemetry", tags=["telemetry"])

# 单进程内存聚合。生产环境多 worker 时应替换为 Prometheus/日志平台/时序库。
_TTFT_RECORDS: deque[dict[str, Any]] = deque(maxlen=5000)
_EVENT_RECORDS: deque[dict[str, Any]] = deque(maxlen=10000)


class TtftReport(BaseModel):
    """TTFT 上报体。

    必填字段只包含定位一次请求所需的最小集合，其余为可选诊断维度；
    extra="allow" 让前端可以先行增加新字段而不会被 422 拒绝。
    """

    model_config = ConfigDict(extra="allow")

    trace_id: str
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

    event_id: str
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
async def report_ttft(data: TtftReport):
    """接收一条 TTFT 指标。

    使用 sendBeacon / keepalive fetch 上报，接口保持同步快速返回：
    指标写入日志即成功，不参与任何事务，失败也不应影响对话主流程。
    """
    payload = data.model_dump(mode="json", exclude_none=True)
    _TTFT_RECORDS.append(payload)
    logger.info("ttft_report %s", data.model_dump_json(exclude_none=True))
    return ApiResponse(code=0, data=None, message="ok")


@router.post("/events", response_model=ApiResponse[None])
async def report_event(data: EventReport):
    """接收页面、流式状态、工具、上传和前端异常事件。"""
    payload = data.model_dump(mode="json", exclude_none=True)
    _EVENT_RECORDS.append(payload)
    log = logger.error if data.level == "error" else logger.info
    log("telemetry_event %s", data.model_dump_json(exclude_none=True))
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


def _within_window(value: datetime, cutoff: datetime) -> bool:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value >= cutoff


def _is_within_window(row: dict[str, Any], field: str, cutoff: datetime) -> bool:
    timestamp = _parse_timestamp(row.get(field))
    return timestamp is not None and _within_window(timestamp, cutoff)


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
    _: User = Depends(get_current_user),
):
    """返回当前进程内的 TTFT 分位、业务事件和最近异常。"""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
    ttft_rows = [
        row
        for row in _TTFT_RECORDS
        if _is_within_window(row, "request_start_at", cutoff)
    ]
    event_rows = [
        row
        for row in _EVENT_RECORDS
        if _is_within_window(row, "occurred_at", cutoff)
    ]

    def values(field: str) -> list[float]:
        result = []
        for row in ttft_rows:
            if (value := _finite_float(row.get(field))) is not None:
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
        mode_values = []
        for row in rows:
            if (value := _finite_float(row.get("ttft_ms"))) is not None:
                mode_values.append(value)
        by_mode.append(
            {
                "mode": mode,
                **_stats(mode_values),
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

    return ApiResponse(
        code=0,
        data={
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
