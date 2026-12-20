import json

import pytest
from fastapi import HTTPException

import services.generation_manager as generation_manager
from api.generation import get_generation_request, resume_generation_request
from api.sse import GenerationReplayResponse, GenerationStreamingResponse
from services.generation_manager import create_generation, remove_generation


@pytest.fixture(autouse=True)
def clear_generation_registry(evaluation_db):
    generation_manager._active_generations.clear()
    generation_manager._generation_snapshots.clear()
    yield
    generation_manager._active_generations.clear()
    generation_manager._generation_snapshots.clear()


def _payloads(frames):
    return [
        json.loads(frame.decode("utf-8").removeprefix("data: ").strip())
        for frame in frames
    ]


@pytest.mark.asyncio
async def test_generation_can_resume_from_event_offset():
    generation = create_generation(user_id=1, conversation_id=2)

    async def stream():
        yield b'data: {"type":"start","generation_id":"g"}\n\n'
        yield b'data: {"type":"delta","content":"first"}\n\n'
        yield b'data: {"type":"delta","content":"second"}\n\n'
        yield b'data: {"type":"done","message_id":11}\n\n'

    initial_response = GenerationStreamingResponse(stream(), generation=generation)
    assert await anext(initial_response.body_iterator)
    await initial_response._handle_disconnect()
    await generation.pump_task

    resume_response = await resume_generation_request(
        generation.generation_id,
        offset=1,
        current_user=type("User", (), {"id": 1})(),
    )
    assert isinstance(resume_response, GenerationReplayResponse)
    resumed_frames = [frame async for frame in resume_response.body_iterator]

    payloads = _payloads(resumed_frames)
    assert [item["type"] for item in payloads] == ["delta", "delta", "done"]
    assert [item.get("content") for item in payloads[:2]] == ["first", "second"]


@pytest.mark.asyncio
async def test_status_endpoint_reports_content_and_rejects_other_user():
    generation = create_generation(user_id=1, conversation_id=2)

    async def stream():
        yield b'data: {"type":"delta","content":"partial"}\n\n'

    response = GenerationStreamingResponse(stream(), generation=generation)
    await anext(response.body_iterator)
    await generation.pump_task
    remove_generation(generation)

    result = await get_generation_request(
        generation.generation_id,
        current_user=type("User", (), {"id": 1})(),
    )

    assert result.data.status == "error"
    assert result.data.content == "partial"
    assert result.data.event_count == 1
    assert result.data.message_id is None

    with pytest.raises(HTTPException) as exc_info:
        await get_generation_request(
            generation.generation_id,
            current_user=type("User", (), {"id": 99})(),
        )
    assert exc_info.value.status_code == 404
