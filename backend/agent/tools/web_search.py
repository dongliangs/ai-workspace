"""
Web Search 工具 —— 为 Agent 提供受控的互联网搜索能力。
===========================================================================
它在整个 Agent 链路中的位置：

    LLM（决定调用 web_search）
        ↓ tool_call: {query, max_results, freshness}
    agent/runtime.py（拼装 assistant tool_calls，逐个执行）
        ↓
    agent/executor.py（从 Registry 查 handler，注入服务端上下文）
        ↓
    本文件 web_search_handler（归一化 → 查缓存 → 调 Tavily → 组装结果）
        ↓
    Tavily Search API（唯一允许访问的外部地址）
        ↓
    ToolResult（result.data 同时用于两处）
        ├─ 序列化后作为 tool message 回灌给 LLM，供其撰写最终回答
        └─ 通过 SSE tool_result 事件推给前端，渲染为“搜索来源”卡片

设计原则：
1. 只访问配置中的固定搜索服务，不允许 LLM 传入任意 URL（防 SSRF）；
2. 返回结构化标题、链接和摘要，不在后端抓取网页正文；
3. 搜索结果先截断再交给 LLM，避免上下文过长和网页提示词注入放大；
4. 使用进程内 TTL + LRU 缓存，减少重复查询和第三方 API 配额消耗；
5. 上游错误只记录日志，向 Agent 返回安全、可理解的错误信息。
===========================================================================
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from typing import Any
from urllib.parse import urlparse

import httpx

from agent.schema import ToolDefinition
from core.config import settings

logger = logging.getLogger(__name__)

# 时间范围白名单：必须与 Tavily time_range 支持的取值保持一致，
# 同时用于兜底校验 LLM 生成的非法参数。
_ALLOWED_FRESHNESS = {"all", "day", "week", "month", "year"}

# 各字段的硬性长度上限：
# - query 过长会浪费第三方配额，也会让缓存键失去复用价值；
# - title/snippet 直接进入 LLM 上下文，截断可控制 token 与提示词注入面积；
# - URL 限制长度并配合协议校验，避免异常超长链接进入前端。
_MAX_QUERY_LENGTH = 400
_MAX_TITLE_LENGTH = 200
_MAX_SNIPPET_LENGTH = 700
_MAX_URL_LENGTH = 2048


class WebSearchError(RuntimeError):
    """搜索服务不可用或返回格式异常时对 Agent 暴露的安全错误。"""


class WebSearchConfigurationError(WebSearchError):
    """搜索工具配置缺失或不合法。"""


@dataclass
class _CacheEntry:
    """缓存条目：保存搜索结果快照及绝对过期时间。"""

    payload: dict[str, Any]
    expires_at: float


class _WebSearchCache:
    """进程内异步 TTL + LRU 缓存。

    说明：
    - 使用 OrderedDict 维护最近最少使用顺序；
    - TTL 到期条目在读取时惰性删除，避免后台清理任务；
    - 锁只保护内存结构，网络请求在锁外执行，避免所有查询串行化；
    - 多 worker 部署时各进程缓存独立，可在后续替换为 Redis。
    """

    def __init__(self) -> None:
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> dict[str, Any] | None:
        """读取缓存并更新 LRU 顺序；过期条目直接删除。"""
        async with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= monotonic():
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return entry.payload

    async def set(
        self,
        key: str,
        payload: dict[str, Any],
    ) -> None:
        """写入缓存，并在超过最大条目数时淘汰最久未使用项。"""
        ttl_seconds = settings.web_search_cache_ttl_seconds
        if ttl_seconds <= 0:
            return

        async with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = _CacheEntry(
                payload=payload,
                expires_at=monotonic() + ttl_seconds,
            )
            while len(self._entries) > settings.web_search_cache_max_entries:
                self._entries.popitem(last=False)

    async def clear(self) -> None:
        """清空缓存，主要供测试和运行期诊断使用。"""
        async with self._lock:
            self._entries.clear()

    async def size(self) -> int:
        """返回当前缓存条目数（只用于测试/诊断）。"""
        async with self._lock:
            return len(self._entries)


# 全局缓存实例：整个进程共享，TTL / 容量由 settings.web_search_* 配置控制。
_web_search_cache = _WebSearchCache()


async def clear_web_search_cache() -> None:
    """清空缓存，主要供测试和运行期诊断使用。"""
    await _web_search_cache.clear()


def _build_http_client() -> httpx.AsyncClient:
    """创建搜索请求客户端。

    单独封装便于测试注入 httpx.MockTransport，不依赖真实外网。
    """
    return httpx.AsyncClient(
        timeout=httpx.Timeout(settings.web_search_timeout_seconds),
        headers={"Accept": "application/json"},
    )


def _normalize_query(query: str) -> str:
    """清理查询文本并限制最大长度。

    LLM 偶尔会生成大量换行或空白，先折叠为单行，避免无意义缓存键分裂。
    """
    normalized = " ".join((query or "").split()).strip()
    if not normalized:
        raise WebSearchConfigurationError("搜索关键词不能为空")
    return normalized[:_MAX_QUERY_LENGTH]


def _normalize_freshness(freshness: str | None) -> str:
    """校验时间范围参数，非法值统一回退到 all。"""
    value = (freshness or "all").strip().lower()
    return value if value in _ALLOWED_FRESHNESS else "all"


def _normalize_max_results(max_results: int | None) -> int:
    """把请求条数限制在服务允许的 1-10 范围内。"""
    try:
        desired = int(max_results) if max_results is not None else 0
    except (TypeError, ValueError):
        desired = 0
    if desired <= 0:
        desired = settings.web_search_max_results
    return max(1, min(10, min(desired, settings.web_search_max_results)))


def _cache_key(
    *,
    provider: str,
    query: str,
    max_results: int,
    freshness: str,
) -> str:
    """生成稳定缓存键。

    查询大小写和空白已规范化；使用 SHA-256 避免把长查询直接作为字典键。
    """
    raw = json.dumps(
        {
            "provider": provider,
            "query": query.casefold(),
            "max_results": max_results,
            "freshness": freshness,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_http_url(value: Any) -> str | None:
    """只接受 http/https URL，过滤 javascript:、file: 等危险协议。"""
    url = str(value or "").strip()
    if not url or len(url) > _MAX_URL_LENGTH:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return url


def _domain_of(url: str) -> str:
    """提取用于来源卡片展示的域名。"""
    return urlparse(url).netloc.lower()


def _parse_tavily_results(
    payload: dict[str, Any],
    *,
    max_results: int,
) -> list[dict[str, Any]]:
    """把 Tavily 响应转换为稳定的内部来源结构。

    同一 URL 只保留一次；摘要截断到固定长度，避免网页内容污染上下文。
    """
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise WebSearchError("联网搜索服务返回格式异常")

    results: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        url = _safe_http_url(item.get("url"))
        if url is None or url in seen_urls:
            continue
        seen_urls.add(url)

        title = " ".join(str(item.get("title") or "").split()).strip()
        snippet = " ".join(str(item.get("content") or "").split()).strip()
        try:
            score = float(item.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        if not math.isfinite(score):
            score = 0.0

        published_at = item.get("published_date")
        if not isinstance(published_at, str) or not published_at.strip():
            published_at = None
        else:
            published_at = published_at.strip()[:40]

        results.append({
            "title": (title or _domain_of(url))[:_MAX_TITLE_LENGTH],
            "url": url,
            "snippet": snippet[:_MAX_SNIPPET_LENGTH],
            "domain": _domain_of(url),
            "published_at": published_at,
            "score": round(score, 4),
        })
        if len(results) >= max_results:
            break
    return results


async def _wait_before_retry(attempt: int) -> None:
    """指数退避等待，测试中可把基础等待配置为 0。"""
    delay = settings.web_search_retry_base_delay_seconds * (2 ** attempt)
    if delay > 0:
        await asyncio.sleep(delay)


async def _request_tavily(
    *,
    query: str,
    max_results: int,
    freshness: str,
) -> list[dict[str, Any]]:
    """调用 Tavily Search API，并在安全条件下执行有限重试。"""
    if settings.web_search_provider.strip().lower() != "tavily":
        raise WebSearchConfigurationError(
            f"暂不支持的联网搜索提供方: {settings.web_search_provider}"
        )
    api_key = (
        settings.web_search_api_key.get_secret_value().strip()
        if settings.web_search_api_key is not None
        else ""
    )
    if not api_key:
        raise WebSearchConfigurationError(
            "联网搜索未配置 WEB_SEARCH_API_KEY，请联系管理员"
        )

    request_body: dict[str, Any] = {
        # api_key 放在请求体中是 Tavily REST API 的约定；日志只记录 query，
        # 不会打印整个请求体，避免密钥落盘。
        "api_key": api_key,
        "query": query,
        # basic 深度足够回答资讯类问题，且延迟和计费都低于 advanced。
        "search_depth": "basic",
        # 关闭“直接生成答案”和“抓取网页原始正文”：
        # 答案由 Agent 自己基于来源总结，正文则交由解析层截断，避免上下文膨胀。
        "include_answer": False,
        "include_raw_content": False,
        "max_results": max_results,
    }
    if freshness != "all":
        # Tavily 使用 time_range 表示结果时间范围；非法值已在入口归一化。
        request_body["time_range"] = freshness

    # 只对“可能瞬时恢复”的错误重试：连接异常、408/429、5xx；
    # 4xx（如 401 密钥错误）重试无意义，直接走脱敏错误返回。
    max_attempts = settings.web_search_max_retries + 1
    async with _build_http_client() as client:
        for attempt in range(max_attempts):
            try:
                response = await client.post(
                    settings.web_search_base_url,
                    json=request_body,
                )
            except httpx.RequestError as exc:
                if attempt < max_attempts - 1:
                    logger.warning(
                        "联网搜索连接失败，准备重试 query=%s attempt=%d: %s",
                        query[:80],
                        attempt + 1,
                        exc,
                    )
                    await _wait_before_retry(attempt)
                    continue
                logger.exception("联网搜索连接失败 query=%s", query[:80])
                raise WebSearchError("联网搜索服务连接失败，请稍后重试") from exc

            if response.status_code in {408, 429} or response.status_code >= 500:
                if attempt < max_attempts - 1:
                    logger.warning(
                        "联网搜索返回可重试状态，准备重试 query=%s status=%d",
                        query[:80],
                        response.status_code,
                    )
                    await _wait_before_retry(attempt)
                    continue

            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                # 不把第三方响应正文直接返回给 LLM，防止泄露 key 或注入内容。
                logger.exception(
                    "联网搜索请求失败 query=%s status=%d",
                    query[:80],
                    response.status_code,
                )
                raise WebSearchError("联网搜索服务暂时不可用，请稍后重试") from exc

            try:
                payload = response.json()
            except ValueError as exc:
                logger.exception("联网搜索返回非 JSON 响应")
                raise WebSearchError("联网搜索服务返回格式异常") from exc
            if not isinstance(payload, dict):
                raise WebSearchError("联网搜索服务返回格式异常")
            return _parse_tavily_results(payload, max_results=max_results)

    # 防御式兜底：正常循环应当在成功或异常路径返回。
    raise WebSearchError("联网搜索服务暂时不可用，请稍后重试")


async def web_search_handler(
    query: str,
    max_results: int | None = None,
    freshness: str = "all",
    **kwargs: Any,
) -> dict[str, Any]:
    """
    执行联网搜索，返回可传给 LLM 和前端卡片的来源数据。

    执行流程：
        1. 归一化入参（去空白/限长、时间范围白名单、条数 1-10 收敛）；
        2. 生成稳定缓存键并查进程内 TTL + LRU 缓存，命中直接返回；
        3. 未命中则调用 Tavily，失败按配置做有限次指数退避重试；
        4. 组装统一返回结构并写回缓存。

    返回结构（前后端共享契约）：
        {
            "query": str,            # 归一化后的查询词
            "provider": str,         # 搜索提供方，目前固定 tavily
            "freshness": str,        # 生效的时间范围
            "fetched_at": str,       # UTC ISO 时间，便于前端展示新鲜度
            "result_count": int,     # 实际返回条数
            "results": [             # 每条来源的结构化字段
                {"title", "url", "snippet", "domain", "published_at", "score"}
            ],
            "cached": bool,          # 本次是否命中缓存
            "found": bool            # 是否有结果，供 LLM 判断是否需要说明“未找到”
        }
    前端 WebSearchSources.vue 只读取 results / cached，其余字段供 LLM 与排障使用。

    Args:
        query: 搜索关键词或完整问题
        max_results: 期望返回条数，最终会限制在 1-10
        freshness: all/day/week/month/year
        **kwargs: 兼容 Executor 注入参数，本工具不使用会话身份
    """
    # 1. 入参归一化：任何 LLM 生成的脏参数都在这里收敛，后续逻辑不再做防御式判断。
    normalized_query = _normalize_query(query)
    normalized_freshness = _normalize_freshness(freshness)
    result_limit = _normalize_max_results(max_results)
    provider = settings.web_search_provider.strip().lower()
    cache_key = _cache_key(
        provider=provider,
        query=normalized_query,
        max_results=result_limit,
        freshness=normalized_freshness,
    )

    # 2. 缓存命中：直接返回快照并标记 cached=True，不消耗第三方配额。
    cached = await _web_search_cache.get(cache_key)
    if cached is not None:
        logger.info("联网搜索命中缓存 query=%s", normalized_query[:80])
        return {**cached, "cached": True, "found": bool(cached.get("results"))}

    # 3. 缓存未命中：调用 Tavily（内部含超时、重试与错误脱敏）。
    results = await _request_tavily(
        query=normalized_query,
        max_results=result_limit,
        freshness=normalized_freshness,
    )

    # 4. 组装结果并写缓存；缓存保存的是不含 cached/found 的快照，
    #    这两个字段在每次返回时根据实际情况动态补充，避免快照语义混乱。
    payload = {
        "query": normalized_query,
        "provider": provider,
        "freshness": normalized_freshness,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "result_count": len(results),
        "results": results,
    }
    await _web_search_cache.set(cache_key, payload)
    logger.info(
        "联网搜索完成 query=%s results=%d",
        normalized_query[:80],
        len(results),
    )
    return {**payload, "cached": False, "found": bool(results)}


# ── 工具定义 ──────────────────────────────────────────────
# ToolDefinition 只描述“LLM 能传什么”，真正的参数校验和网络访问全部在 handler 中，
# 不能把安全边界交给 Schema 或提示词。

web_search_definition = ToolDefinition(
    name="web_search",
    description=(
        "联网搜索公开网页信息。适用于最新资讯、实时数据、外部事实、"
        "市场动态或用户明确要求联网查询的问题。"
        "只能传入搜索关键词，不能传入 URL；返回结果包含标题、摘要和来源链接。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "简洁、具体的搜索关键词或问题，最多 400 字符",
            },
            "max_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10,
                "description": "期望返回的来源数量，默认使用服务端配置",
            },
            "freshness": {
                "type": "string",
                "enum": ["all", "day", "week", "month", "year"],
                "description": "结果时间范围，默认 all",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    },
)
