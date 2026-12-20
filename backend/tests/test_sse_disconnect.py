import asyncio

import pytest

from api.sse import GenerationStreamingResponse
import services.generation_manager as generation_manager
from services.generation_manager import (
    create_generation,
    get_generation,
    is_generation_finished,
    request_generation_cancel,
)


@pytest.fixture(autouse=True)
def clear_generation_registry(evaluation_db):
    generation_manager._active_generations.clear()
    generation_manager._generation_snapshots.clear()
    yield
    generation_manager._active_generations.clear()
    generation_manager._generation_snapshots.clear()


@pytest.mark.asyncio
async def test_disconnect_keeps_background_generation_running():
    generation = create_generation(user_id=1, conversation_id=2)
    closed_event = asyncio.Event()

    async def stream():
        try:
            yield b"data: first\n\n"
            await asyncio.sleep(0)
            yield b"data: second\n\n"
        finally:
            closed_event.set()

    body = stream()
    response = GenerationStreamingResponse(body, generation=generation)

    # 先消费一帧，模拟 SSE 已经开始向客户端发送。
    assert await anext(response.body_iterator) == b"data: first\n\n"

    await response._handle_disconnect()
    assert generation.detached is True
    assert generation.cancel_event.is_set() is False
    await generation.pump_task

    assert generation.events == [
        b"data: first\n\n",
        b"data: second\n\n",
    ]
    assert is_generation_finished(generation) is True
    assert closed_event.is_set() is True


@pytest.mark.asyncio
async def test_disconnect_does_not_override_user_cancel_reason():
    generation = create_generation(user_id=1, conversation_id=2)
    request_generation_cancel(generation, reason="user")

    async def stream():
        yield b"data: first\n\n"

    response = GenerationStreamingResponse(stream(), generation=generation)
    await anext(response.body_iterator)
    await response._handle_disconnect()
    await generation.pump_task

    assert generation.cancel_reason == "user"


@pytest.mark.asyncio
async def test_generation_snapshot_is_available_to_owner_after_disconnect():
    generation = create_generation(user_id=1, conversation_id=2)

    async def stream():
        yield b'data: {"type":"delta","content":"hello"}\n\n'
        yield b'data: {"type":"done","message_id":9}\n\n'

    response = GenerationStreamingResponse(stream(), generation=generation)
    await anext(response.body_iterator)
    await response._handle_disconnect()
    await generation.pump_task

    snapshot = get_generation(generation.generation_id, user_id=1)
    assert snapshot is generation
    assert generation.status == "completed"
    assert "".join(generation.content_parts) == "hello"
    assert generation.message_id == 9
    assert get_generation(generation.generation_id, user_id=99) is None


def test_streaming_response_exposes_generation_id_header():
    generation = create_generation(user_id=1, conversation_id=2)

    async def stream():
        if False:
            yield b""

    response = GenerationStreamingResponse(stream(), generation=generation)

    assert response.media_type == "text/event-stream"
    assert response.headers["x-generation-id"] == generation.generation_id
