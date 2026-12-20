import asyncio
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.sse import GenerationReplayResponse, GenerationStreamingResponse
from api.telemetry import get_telemetry_summary, review_sample
from services.generation_manager import create_generation, remove_generation
from services.quality import Review, evaluate
from services.run_metrics import current_metrics


def test_retrieval_counts_missed_chunks_no_duplicate_credit_and_missing_labels():
    rows = [
        dict(mode="knowledge", chunks=["1:3", "1:3", "2:1"],
             review=Review(relevant=["1:3", "2:1"], claims=4, supported=3).model_dump()),
        dict(mode="knowledge", chunks=[], review=Review(relevant=["3:2"]).model_dump()),
        dict(mode="knowledge", chunks=["4:1"], review=None),
    ]
    q = evaluate(rows, 2)
    assert q["recall"]["value"] == 0.3333
    assert q["precision"]["value"] == 0.25
    assert q["faithfulness"]["value"] == 0.75
    assert q["first_success"]["value"] is None
    with pytest.raises(ValidationError):
        Review(claims=1, supported=2)


async def test_usage_and_review_are_scoped_and_not_duplicated_by_replay(evaluation_db):
    owner, other = SimpleNamespace(id=810), SimpleNamespace(id=811)
    h = create_generation(owner.id, 13, mode="agent")

    async def events():
        m = current_metrics.get()
        m.start_call(0)
        m.observe_usage(SimpleNamespace(usage=SimpleNamespace(prompt_tokens=14, completion_tokens=3)))
        yield b'data: {"type":"tool_start","tool":"calculator"}\n\n'
        yield b'data: {"type":"tool_result","tool":"calculator","status":"error"}\n\n'
        m.start_call(0)
        m.observe_usage(SimpleNamespace(response=SimpleNamespace(usage=SimpleNamespace(input_tokens=20,output_tokens=7))))
        yield b'data: {"type":"text","content":"ok"}\n\n'
        yield b'data: {"type":"done","message_id":21}\n\n'

    try:
        response = GenerationStreamingResponse(events(), generation=h)
        frames = [f async for f in response.body_iterator]
        assert [f async for f in GenerationReplayResponse(h).body_iterator] == frames
        assert current_metrics.get() is None
        review = Review(success=True, first_attempt=True, correct_calls=0)
        with pytest.raises(HTTPException) as denied:
            await review_sample(h.generation_id, review, other)
        assert denied.value.status_code == 404
        assert not (await get_telemetry_summary(60, other)).data["samples"]
        await review_sample(h.generation_id, review, owner)
        await review_sample(h.generation_id, review, owner)
        await evaluation_db()
        result = (await get_telemetry_summary(60, owner)).data
        agent = next(row for row in result["stages"] if row["mode"] == "agent")
        assert (agent["count"], agent["calls"], agent["reported_calls"]) == (1, 2, 2)
        assert (agent["input_tokens"], agent["output_tokens"]) == (34, 10)
        q = result["quality"]
        assert q["task_success"]["value"] == 1
        assert q["first_success"]["value"] == 0
        assert q["recovery"]["value"] == 1
        assert q["tool_accuracy"]["value"] == 0
        assert q["agent_reviewed"] == 1
    finally:
        remove_generation(h)


async def test_fast_chat_accepts_text_and_ignores_usage_frames(monkeypatch):
    from services import llm_service as llm
    monkeypatch.setattr(llm.settings, "deepseek_fast_reply", True)
    monkeypatch.setattr(llm.settings, "deepseek_model", "deepseek-flash")
    monkeypatch.setattr(llm.settings, "deepseek_base_url", "https://api.deepseek.com")

    async def chunks():
        for text in ("one", "two"):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text, tool_calls=None))])
        yield SimpleNamespace(choices=[])

    async def create(**kwargs):
        assert kwargs["stream"] and kwargs["stream_options"]["include_usage"]
        assert kwargs["extra_body"]["thinking"]["type"] == "disabled"
        return chunks()

    monkeypatch.setattr(llm.client.chat.completions, "create", create)
    assert [s async for s in llm.chat_with_llm_stream([])] == ["one", "two"]


async def test_rag_stream_delivers_before_completion_and_preserves_retrieval(monkeypatch, evaluation_db):
    from services import rag_service as rag

    release = asyncio.Event()
    owner = SimpleNamespace(id=815)
    handle = create_generation(owner.id, 21, mode="knowledge")
    chunks = [dict(content="首段证据", document_id=23, chunk_index=2, page_number=3, score=0.9)]

    async def model(messages):
        assert "首段证据" in messages[-1]["content"]
        yield "首段"
        await release.wait()
        yield "续写"

    monkeypatch.setattr(rag, "run_retrieval_sync", AsyncMock(return_value=chunks))
    monkeypatch.setattr(rag, "_get_document_names", AsyncMock(return_value={23: "参考.txt"}))
    monkeypatch.setattr(rag, "AsyncSessionLocal", nullcontext)
    monkeypatch.setattr(rag, "chat_with_llm_stream", model)
    monkeypatch.setattr(rag, "_persist_assistant_message", AsyncMock(return_value=750))
    source = rag.rag_chat_stream(question="问题", user_id=owner.id, kb_id=3,
                                 conversation_id=21, generation=handle)
    stream = GenerationStreamingResponse(source, generation=handle).body_iterator
    try:
        for kind in ("start", "retrieval_start", "retrieval_result", "text"):
            event = json.loads((await asyncio.wait_for(anext(stream), 2))[6:])
            assert event["type"] == kind
        assert event["content"] == "首段" and not handle.finished
        release.set()
        assert [json.loads(frame[6:])["type"] async for frame in stream] == ["text", "done"]
        review = Review(relevant=["23:2", "23:3"], claims=2, supported=1)
        await review_sample(handle.generation_id, review, owner)
        await evaluation_db()
        result = (await get_telemetry_summary(60, owner)).data
        sample = result["samples"][0]
        assert sample["kb_id"] == 3
        assert sample["chunks"] == ["23:2"] and sample["text_frames"] == 2
        assert sample["message_id"] == 750 and sample["retrieval_ms"] is not None
        assert result["quality"]["recall"]["value"] == 0.5
        assert result["quality"]["faithfulness"]["value"] == 0.5
    finally:
        release.set()
        if handle.pump_task:
            await handle.pump_task
        remove_generation(handle)


async def test_agent_rejects_unavailable_or_malformed_calls_before_execution(monkeypatch):
    from agent import runtime
    from services.run_metrics import RunMetrics

    async def model(messages, tools):
        if not messages:
            yield dict(type="tool_call_delta", index=0, name="not_allowed", arguments="{}")
            yield dict(type="tool_call_delta", index=1, name="calculator", arguments="[]")
        else:
            yield dict(type="text", content="无法完成")

    execute = AsyncMock()
    monkeypatch.setattr(runtime, "execute_tool", execute)
    monkeypatch.setattr(runtime, "chat_with_tools_stream", model)
    registry = SimpleNamespace(get_definitions=lambda _: [{"function": {"name": "calculator"}}])
    metrics = RunMetrics("agent")
    token = current_metrics.set(metrics)
    try:
        stream = runtime.AgentRuntime(registry).run(runtime.AgentContext())
        events = [e async for e in stream]
        assert [e["status"] for e in events if e["type"] == "tool_result"] == ["error", "error"]
        assert metrics.violations == 2
        execute.assert_not_awaited()
    finally:
        current_metrics.reset(token)


async def test_review_evidence_checks_document_owner_and_kb_before_reading(monkeypatch):
    from api import document
    from knowledge import vector_store
    from unittest.mock import Mock

    query = Mock(return_value=[{"chunk_index": 11, "text": "B"}, {"chunk_index": 10, "text": "A"}])
    monkeypatch.setattr(vector_store, "_get_pymilvus_client", lambda: SimpleNamespace(query=query))
    owner = SimpleNamespace(id=99)
    lookup = AsyncMock(side_effect=[None, SimpleNamespace(knowledge_base_id=5),
                                   SimpleNamespace(knowledge_base_id=3, id=7, chunk_count=12)])
    monkeypatch.setattr(document, "get_document", lookup)
    for _ in range(2):
        with pytest.raises(HTTPException) as response:
            await document.list_document_chunks(3, 7, 10, 10, owner, None)
        assert response.value.status_code == 404
    query.assert_not_called()
    result = await document.list_document_chunks(3, 7, 10, 10, owner, None)
    lookup.assert_awaited_with(None, 7, 99)
    assert result.data == [{"index": 10, "text": "A"}, {"index": 11, "text": "B"}]
    assert query.call_args.kwargs["filter"] == (
        "user_id == 99 and kb_id == 3 and document_id == 7 and chunk_index >= 10 and chunk_index < 20"
    )
