from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.telemetry import (EventReport, TtftReport, get_telemetry_summary, report_event,
                           report_ttft, review_sample)
from api.sse import GenerationStreamingResponse
from services.generation_manager import create_generation, remove_generation
from services.quality import Review


async def test_reopen_keeps_one_copy_per_account_and_latest_review(evaluation_db):
    owner, other = SimpleNamespace(id=21), SimpleNamespace(id=22)
    now = datetime.now(timezone.utc)
    ttft = TtftReport(trace_id="one", mode="agent", request_start_at=int(now.timestamp()*1000),
                      ttft_ms=450, total_duration_ms=810)
    event = EventReport(event_id="one", event="stream_error", level="error", occurred_at=now,
                        properties={"error_message": "timeout", "prompt": "never save"})
    for _ in range(2):
        await report_ttft(ttft, owner)
        await report_event(event, owner)
    await report_ttft(ttft.model_copy(update={"ttft_ms": 99}), other)
    handle = create_generation(owner.id, 9, mode="agent")

    async def frames():
        yield b'data: {"type":"text","content":"hello"}\n\n'
        yield b'data: {"type":"done","message_id":5}\n\n'

    try:
        response = GenerationStreamingResponse(frames(), generation=handle)
        assert len([frame async for frame in response.body_iterator]) == 2
        await review_sample(handle.generation_id, Review(success=False, first_attempt=True), owner)
        await evaluation_db()
        assert (await get_telemetry_summary(60, owner)).data["quality"]["task_success"]["value"] == 0
        await review_sample(handle.generation_id, Review(success=True, first_attempt=True), owner)
        await evaluation_db()
        data = (await get_telemetry_summary(60, owner)).data
        assert data["total_requests"] == 1 and data["ttft"]["p50_ms"] == 450
        assert data["by_mode"][0]["duration"]["avg_ms"] == 810
        assert data["events"] == [{"event": "stream_error", "level": "error", "count": 1}]
        assert data["recent_errors"][0]["message"] == "timeout"
        assert data["samples"][0]["review"]["success"] is True
        assert data["quality"]["first_success"]["value"] == 1
        assert data["quality"]["agent_reviewed"] == 1
        isolated = (await get_telemetry_summary(60, other)).data
        assert not isolated["samples"] and not isolated["events"]
        assert isolated["ttft"]["p50_ms"] == 99
        with pytest.raises(HTTPException) as exc:
            await review_sample(handle.generation_id, Review(success=False, first_attempt=True), other)
        assert exc.value.status_code == 404
    finally:
        remove_generation(handle)


async def test_failed_metrics_write_does_not_break_stream(monkeypatch):
    from services import evaluation_store
    from unittest.mock import AsyncMock

    failed = AsyncMock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(evaluation_store, "append", failed)
    handle = create_generation(91, 7)
    expected = [b'data: {"type":"text","content":"partial"}\n\n', b'data: {"type":"done"}\n\n']

    async def frames():
        for frame in expected:
            yield frame

    try:
        response = GenerationStreamingResponse(frames(), generation=handle)
        assert [frame async for frame in response.body_iterator] == expected
        failed.assert_awaited_once()
        assert handle.source_finished and handle.status == "completed"
    finally:
        remove_generation(handle)
