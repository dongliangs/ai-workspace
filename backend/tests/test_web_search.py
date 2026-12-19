import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

import agent.bootstrap as bootstrap_module
import agent.tools.web_search as web_search_module
from agent.registry import ToolRegistry
from agent.tools.web_search import (
    WebSearchConfigurationError,
    WebSearchError,
    clear_web_search_cache,
    web_search_definition,
    web_search_handler,
)


def _configure_web_search(
    monkeypatch: pytest.MonkeyPatch,
    *,
    api_key: str | None = "test-key",
    max_retries: int = 0,
    cache_ttl: float = 60.0,
) -> None:
    """为每个测试设置独立、确定性的搜索配置。"""
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_api_key",
        SecretStr(api_key) if api_key is not None else None,
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_provider",
        "tavily",
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_base_url",
        "https://api.tavily.com/search",
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_timeout_seconds",
        2.0,
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_max_results",
        5,
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_max_retries",
        max_retries,
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_retry_base_delay_seconds",
        0.0,
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_cache_ttl_seconds",
        cache_ttl,
    )
    monkeypatch.setattr(
        web_search_module.settings,
        "web_search_cache_max_entries",
        32,
    )


def _mock_client(
    monkeypatch: pytest.MonkeyPatch,
    handler,
) -> None:
    """给搜索模块注入 httpx MockTransport，避免测试访问真实网络。"""
    monkeypatch.setattr(
        web_search_module,
        "_build_http_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=0.5,
        ),
    )


@pytest.fixture(autouse=True)
async def clear_cache():
    await clear_web_search_cache()
    yield
    await clear_web_search_cache()


def test_web_search_tool_schema():
    assert web_search_definition.name == "web_search"
    parameters = web_search_definition.parameters
    assert parameters["required"] == ["query"]
    assert parameters["properties"]["freshness"]["enum"] == [
        "all",
        "day",
        "week",
        "month",
        "year",
    ]
    assert parameters["additionalProperties"] is False


def test_web_search_is_registered_by_bootstrap(monkeypatch):
    local_registry = ToolRegistry()
    monkeypatch.setattr(bootstrap_module, "registry", local_registry)

    bootstrap_module.register_all_tools()

    assert "web_search" in local_registry.list_names()


@pytest.mark.asyncio
async def test_web_search_requires_api_key(monkeypatch):
    _configure_web_search(monkeypatch, api_key=None)

    with pytest.raises(WebSearchConfigurationError, match="WEB_SEARCH_API_KEY"):
        await web_search_handler("最新 AI 新闻")


@pytest.mark.asyncio
async def test_web_search_filters_results_and_uses_cache(monkeypatch):
    _configure_web_search(monkeypatch, cache_ttl=60)
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "OpenAI News",
                        "url": "https://example.com/news?id=1",
                        "content": "  First   result content.  ",
                        "score": 0.91,
                        "published_date": "2026-11-09",
                    },
                    {
                        "title": "Unsafe URL",
                        "url": "javascript:alert(1)",
                        "content": "must be ignored",
                    },
                    {
                        "title": "Duplicate",
                        "url": "https://example.com/news?id=1",
                        "content": "duplicate URL",
                    },
                    {
                        "title": "Second",
                        "url": "https://docs.example.com/page",
                        "content": "x" * 1000,
                        "score": "0.72",
                    },
                ]
            },
        )

    _mock_client(monkeypatch, handler)

    first = await web_search_handler("  AI   News  ", max_results=5)
    second = await web_search_handler("ai news", max_results=5)

    assert first["found"] is True
    assert first["cached"] is False
    assert second["cached"] is True
    assert len(first["results"]) == 2
    assert first["results"][0]["domain"] == "example.com"
    assert first["results"][0]["snippet"] == "First result content."
    assert len(first["results"][1]["snippet"]) == 700

    # 相同查询和参数只访问一次上游，且请求体中不会出现 javascript URL。
    assert len(requests) == 1
    assert requests[0]["query"] == "AI News"
    assert requests[0]["api_key"] == "test-key"


@pytest.mark.asyncio
async def test_web_search_cache_expires(monkeypatch):
    _configure_web_search(monkeypatch, cache_ttl=0.01)
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(
            200,
            json={
                "results": [{
                    "title": "Result",
                    "url": f"https://example.com/{call_count}",
                    "content": "content",
                }]
            },
        )

    _mock_client(monkeypatch, handler)

    first = await web_search_handler("缓存过期测试")
    await asyncio.sleep(0.02)
    second = await web_search_handler("缓存过期测试")

    assert first["cached"] is False
    assert second["cached"] is False
    assert call_count == 2


@pytest.mark.asyncio
async def test_web_search_retries_transient_status(monkeypatch):
    _configure_web_search(monkeypatch, max_retries=1)
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(503, json={"detail": "temporary"})
        return httpx.Response(
            200,
            json={
                "results": [{
                    "title": "Recovered",
                    "url": "https://example.com/recovered",
                    "content": "ok",
                }]
            },
        )

    _mock_client(monkeypatch, handler)

    result = await web_search_handler("重试测试")

    assert result["found"] is True
    assert result["results"][0]["title"] == "Recovered"
    assert call_count == 2


@pytest.mark.asyncio
async def test_web_search_hides_upstream_error_body(monkeypatch):
    _configure_web_search(monkeypatch, max_retries=0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"detail": "secret upstream error body"},
        )

    _mock_client(monkeypatch, handler)

    with pytest.raises(WebSearchError) as exc_info:
        await web_search_handler("错误脱敏测试")

    assert "secret upstream error body" not in str(exc_info.value)
    assert "暂时不可用" in str(exc_info.value)


@pytest.mark.asyncio
async def test_web_search_rejects_blank_query(monkeypatch):
    _configure_web_search(monkeypatch)

    with pytest.raises(WebSearchConfigurationError, match="不能为空"):
        await web_search_handler("   ")
