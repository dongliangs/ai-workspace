import asyncio
import json
import logging
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import AsyncIterable, AsyncIterator
from services.run_metrics import RunMetrics, current_metrics

logger = logging.getLogger(__name__)

GENERATION_RETENTION_SECONDS = 30 * 60
MAX_RETAINED_GENERATIONS = 200


@dataclass
class GenerationHandle:
    """一次正在执行的生成任务句柄。"""

    generation_id: str
    user_id: int
    conversation_id: int
    mode: str = "chat"
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    # 取消原因用于区分用户主动停止、SSE 客户端断连和上游生成异常。
    # 它只记录第一次取消原因，后续清理不会覆盖更准确的业务原因。
    cancel_reason: str | None = None
    # 是否已经正常走到 done/error/cancelled 等终止路径。
    # 响应层据此判断生成器是否在完成前被客户端提前关闭。
    finished: bool = False
    # 生成状态：running / completed / cancelled / error。
    status: str = "running"
    content_parts: list[str] = field(default_factory=list)
    message_id: int | None = None
    tool_results: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    # 响应断开只代表当前消费者离开，后台生产者仍需继续运行。
    detached: bool = False
    source_started: bool = False
    source_finished: bool = False
    events: list[bytes] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    pump_task: asyncio.Task | None = field(default=None, repr=False)
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime | None = None


# 当前部署是单进程，任务句柄可以直接保存在内存中。
# 多 worker 部署时，需要改用 Redis Pub/Sub 或其他跨进程取消机制。
_active_generations: dict[str, GenerationHandle] = {}
# 已完成任务保留一段时间，供刷新页面后查询最近生成结果。
# 当前仍是单进程内存实现；多 worker/多实例需要 Redis 或持久化任务表。
_generation_snapshots: OrderedDict[str, GenerationHandle] = OrderedDict()


def _prune_generations(now: datetime | None = None) -> None:
    """清理过期终态快照，并对总保留数做硬上限。"""
    current = now or datetime.now(timezone.utc)
    for generation_id, handle in list(_generation_snapshots.items()):
        if handle.expires_at is not None and handle.expires_at <= current:
            if _active_generations.get(generation_id) is not handle:
                _generation_snapshots.pop(generation_id, None)

    while len(_generation_snapshots) > MAX_RETAINED_GENERATIONS:
        removable = next(
            (
                generation_id
                for generation_id, handle in _generation_snapshots.items()
                if handle.finished and _active_generations.get(generation_id) is not handle
            ),
            None,
        )
        if removable is None:
            break
        _generation_snapshots.pop(removable, None)


def _notify_changed(handle: GenerationHandle) -> None:
    """唤醒当前订阅者，并为后续等待创建新 Event，避免重复消费旧通知。"""
    previous = handle.changed
    handle.changed = asyncio.Event()
    previous.set()


def create_generation(user_id: int, conversation_id: int, *, mode: str = "chat") -> GenerationHandle:
    """注册一次新的生成任务，并生成不可预测的外部生成 ID。"""
    _prune_generations()
    handle = GenerationHandle(
        generation_id=uuid.uuid4().hex,
        user_id=user_id,
        conversation_id=conversation_id,
        mode=mode,
    )
    _active_generations[handle.generation_id] = handle
    _generation_snapshots[handle.generation_id] = handle
    return handle


def cancel_generation(
    generation_id: str,
    user_id: int,
) -> GenerationHandle | None:
    """校验归属后设置取消信号；不属于当前用户时返回 None。"""
    handle = _active_generations.get(generation_id)
    if handle is None or handle.user_id != user_id:
        return None

    request_generation_cancel(handle, reason="user")
    return handle


def request_generation_cancel(
    handle: GenerationHandle,
    *,
    reason: str,
) -> bool:
    """请求停止生成，并记录第一次触发取消的原因。

    返回值表示本次调用是否真正改变了取消原因。重复请求（例如用户点击
    停止后网络又断开）会保留最早的原因，避免日志和持久化信息来回变化。
    """
    if handle.finished:
        return False

    changed = handle.cancel_reason is None
    if changed:
        handle.cancel_reason = reason
    # 即使原因已经存在，也要确保事件处于 set 状态，便于所有等待方
    # 通过同一个 cancel_event 协作式退出。
    handle.cancel_event.set()
    return changed


def mark_generation_finished(handle: GenerationHandle) -> None:
    """标记生成已经走到业务终止路径。

    该函数应在发送 done/error/cancelled 终止帧之前调用。响应层只有在
    finished=False 时才会把生成器关闭识别为“客户端提前断连”。
    """
    handle.finished = True
    handle.updated_at = datetime.now(timezone.utc)


def is_generation_finished(handle: GenerationHandle) -> bool:
    """返回生成是否已经自然进入终止路径。"""
    return handle.finished


def get_generation_cancel_reason(handle: GenerationHandle) -> str | None:
    """返回第一次记录的取消原因。"""
    return handle.cancel_reason


def remove_generation(handle: GenerationHandle) -> None:
    """从活动表移除任务，但保留短时终态快照供刷新恢复。"""
    current = _active_generations.get(handle.generation_id)
    if current is handle:
        _active_generations.pop(handle.generation_id, None)
    if not handle.finished:
        handle.finished = True
        if handle.status == "running":
            handle.status = "cancelled" if handle.cancel_reason else "error"
    handle.updated_at = datetime.now(timezone.utc)
    handle.expires_at = handle.updated_at + timedelta(
        seconds=GENERATION_RETENTION_SECONDS
    )
    _prune_generations()


def is_generation_cancelled(handle: GenerationHandle) -> bool:
    """判断用户是否已经请求停止生成。"""
    return handle.cancel_event.is_set()


def get_generation(generation_id: str, user_id: int) -> GenerationHandle | None:
    """按归属读取活动或短时保留的生成快照。"""
    _prune_generations()
    handle = _generation_snapshots.get(generation_id)
    if handle is None or handle.user_id != user_id:
        return None
    return handle


def mark_generation_detached(handle: GenerationHandle) -> None:
    """标记当前 SSE 消费者已断开；后台生产者继续执行。"""
    handle.detached = True
    handle.updated_at = datetime.now(timezone.utc)


def _record_event(handle: GenerationHandle, frame: bytes) -> None:
    """缓存原始 SSE 帧，并提取恢复查询需要的终态和正文快照。"""
    handle.events.append(frame)
    handle.updated_at = datetime.now(timezone.utc)

    try:
        text = frame.decode("utf-8").strip()
        if not text.startswith("data: "):
            return
        payload = json.loads(text.removeprefix("data: "))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return

    event_type = payload.get("type")
    metrics = current_metrics.get()
    if metrics is not None:
        metrics.event(payload)
    if event_type in {"delta", "text"} and isinstance(payload.get("content"), str):
        handle.content_parts.append(payload["content"])
    elif event_type == "tool_result":
        handle.tool_results.append(
            {
                "tool": payload.get("tool"),
                "status": payload.get("status"),
                "result": payload.get("result"),
            }
        )
    elif event_type == "retrieval_result":
        handle.sources = list(payload.get("sources") or [])
    elif event_type == "done":
        handle.status = "completed"
    elif event_type == "cancelled":
        handle.status = "cancelled"
    elif event_type == "error":
        handle.status = "error"

    if event_type in {"done", "cancelled", "error"}:
        handle.finished = True
        if isinstance(payload.get("message_id"), int):
            handle.message_id = payload["message_id"]


def start_generation_pump(
    handle: GenerationHandle,
    source: AsyncIterable[bytes],
) -> asyncio.Task:
    """启动与 HTTP 连接解耦的生产者任务。

    原始响应迭代器和恢复请求都只订阅 `handle.events`。客户端断开时，
    响应迭代器退出，但本任务继续消费业务生成器，直到 done/error/cancelled。
    """
    if handle.pump_task is not None:
        return handle.pump_task

    async def pump() -> None:
        metrics = RunMetrics(handle.mode)
        token = current_metrics.set(metrics)
        try:
            async for frame in source:
                _record_event(handle, frame)
                _notify_changed(handle)
        except asyncio.CancelledError:
            if not handle.finished:
                handle.status = "cancelled" if handle.cancel_reason else "error"
            raise
        except Exception:
            logger.exception(
                "生成生产者异常 generation_id=%s",
                handle.generation_id,
            )
            if not handle.finished:
                handle.status = "error"
        finally:
            if not handle.finished:
                handle.status = "cancelled" if handle.cancel_reason else "error"
            handle.finished = True
            handle.updated_at = datetime.now(timezone.utc)
            current_metrics.reset(token)
            try:
                await asyncio.wait_for(metrics.finish(handle), timeout=3)
            except Exception:
                logger.exception("生成指标写入失败")
            finally:
                handle.source_finished = True
                _notify_changed(handle)
                _prune_generations()

    handle.source_started = True
    handle.pump_task = asyncio.create_task(
        pump(),
        name=f"generation-{handle.generation_id}",
    )
    return handle.pump_task


async def iterate_generation_events(
    handle: GenerationHandle,
    *,
    offset: int = 0,
) -> AsyncIterator[bytes]:
    """从指定事件序号订阅生成结果，已有事件先回放，再等待增量。"""
    cursor = max(offset, 0)
    while True:
        changed = handle.changed
        while cursor < len(handle.events):
            event = handle.events[cursor]
            cursor += 1
            yield event

        if handle.source_finished:
            return
        await changed.wait()
