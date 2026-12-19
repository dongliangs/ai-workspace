"""SSE 响应封装：把 HTTP 消费端与后台生成生产者解耦。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterable, Awaitable, Callable

from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse

from services.generation_manager import (
    GenerationHandle,
    iterate_generation_events,
    is_generation_finished,
    mark_generation_detached,
    start_generation_pump,
)

logger = logging.getLogger(__name__)


class GenerationStreamingResponse(StreamingResponse):
    """带生成生命周期的 SSE 响应。

    为什么不直接在业务生成器里轮询 request.is_disconnected()：
    Starlette 的 StreamingResponse 已经在后台监听 ASGI 的 http.disconnect
    事件。两个消费者同时读取 receive() 会竞争同一个 ASGI 消息，可能导致
    响应层漏掉断连事件。因此这里复用 Starlette 的断连检测，只在响应
    退出时解除当前 SSE 订阅，后台生产者继续执行并缓存事件。
    页面刷新后可通过 generation id 查询快照或从指定事件序号恢复。
    用户主动停止仍通过取消接口设置协作式 cancel_event。
    """

    def __init__(
        self,
        content: AsyncIterable[bytes],
        *,
        generation: GenerationHandle,
        status_code: int = 200,
    ) -> None:
        self._source = content
        headers = {
            # 禁止浏览器和常见反向代理缓存 SSE 内容。
            "Cache-Control": "no-cache",
            # Nginx 等代理需要该响应头才会实时转发每一帧。
            "X-Accel-Buffering": "no",
            # 响应头和 start 事件都携带 ID，兼容无法读取自定义响应头的客户端。
            "X-Generation-ID": generation.generation_id,
        }
        super().__init__(
            content=self._consume_events(),
            status_code=status_code,
            media_type="text/event-stream",
            headers=headers,
        )
        self.generation = generation
        self._disconnect_handled = False

    async def _consume_events(self):
        """订阅后台 pump，HTTP 响应不再直接拥有业务生成器。"""
        start_generation_pump(self.generation, self._source)
        async for frame in iterate_generation_events(self.generation):
            yield frame

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        """执行 SSE 响应，并在断连或取消时完成清理。"""
        try:
            await super().__call__(scope, receive, send)
        except (asyncio.CancelledError, ClientDisconnect):
            # Starlette 检测到 http.disconnect 后，在部分 ASGI 版本中会
            # 取消响应任务，而不是正常 return；显式记录后继续向上抛出，
            # 不吞掉服务器的取消信号。
            await self._handle_disconnect()
            raise
        finally:
            # 兼容没有在断连时抛异常的 ASGI 版本。只要业务生成器没有
            # 走到 done/error/cancelled 终止路径，就视为客户端提前断开。
            if not is_generation_finished(self.generation):
                await self._handle_disconnect()

    async def _handle_disconnect(self) -> None:
        """标记消费者断开，但不中断后台生产者。"""
        if self._disconnect_handled or is_generation_finished(self.generation):
            return
        self._disconnect_handled = True
        mark_generation_detached(self.generation)
        logger.info(
            "SSE 客户端断开，后台继续生成 generation_id=%s",
            self.generation.generation_id,
        )


class GenerationReplayResponse(StreamingResponse):
    """从指定事件序号回放已有内容，并继续订阅后续增量。"""

    def __init__(
        self,
        generation: GenerationHandle,
        *,
        offset: int = 0,
    ) -> None:
        super().__init__(
            content=iterate_generation_events(generation, offset=offset),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Generation-ID": generation.generation_id,
            },
        )
