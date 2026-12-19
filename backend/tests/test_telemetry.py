from datetime import datetime, timedelta, timezone

import pytest

import api.telemetry as telemetry


def _ttft(
    trace_id: str,
    *,
    mode: str = "chat",
    ttft_ms: float | None = 100,
    error_code: str | None = None,
    user_stopped: bool = False,
) -> dict:
    return {
        "trace_id": trace_id,
        "mode": mode,
        "request_start_at": datetime.now(timezone.utc).isoformat(),
        "ttft_ms": ttft_ms,
        "network_ttft_ms": 40,
        "render_ttft_ms": 10,
        "error_code": error_code,
        "user_stopped": user_stopped,
    }


@pytest.mark.asyncio
async def test_summary_aggregates_ttft_and_events():
    telemetry._TTFT_RECORDS.clear()
    telemetry._EVENT_RECORDS.clear()
    telemetry._TTFT_RECORDS.extend(
        [
            _ttft("fast", ttft_ms=100),
            _ttft("slow", mode="agent", ttft_ms=300),
            _ttft("failed", ttft_ms=None, error_code="stream"),
            _ttft("stopped", ttft_ms=None, user_stopped=True),
        ]
    )
    telemetry._EVENT_RECORDS.append(
        {
            "event": "frontend_error",
            "level": "error",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "route": "/chat",
            "properties": {
                "source": "window",
                "error_message": "boom",
            },
        }
    )

    result = await telemetry.get_telemetry_summary(
        window_minutes=60,
        _=object(),
    )
    data = result.data

    assert data["total_requests"] == 4
    assert data["completed_requests"] == 2
    assert data["error_requests"] == 1
    assert data["stopped_requests"] == 1
    assert data["ttft"]["count"] == 2
    assert data["ttft"]["p50_ms"] == 200
    assert data["success_rate"] == 0.5
    assert data["recent_errors"][0]["message"] == "boom"


@pytest.mark.asyncio
async def test_summary_skips_missing_invalid_and_out_of_window_rows():
    telemetry._TTFT_RECORDS.clear()
    telemetry._EVENT_RECORDS.clear()
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    telemetry._TTFT_RECORDS.extend(
        [
            _ttft("valid", ttft_ms=88),
            {"mode": "chat", "ttft_ms": 1},
            {
                "trace_id": "invalid-time",
                "mode": "chat",
                "request_start_at": "not-a-date",
                "ttft_ms": 1,
            },
            {
                "trace_id": "old",
                "mode": "chat",
                "request_start_at": old,
                "ttft_ms": 999,
            },
            _ttft("nan", ttft_ms=float("nan")),
        ]
    )

    result = await telemetry.get_telemetry_summary(
        window_minutes=60,
        _=object(),
    )
    data = result.data

    assert data["total_requests"] == 2
    assert data["ttft"]["count"] == 1
    assert data["ttft"]["p50_ms"] == 88
