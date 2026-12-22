"""网页读取验收：离线模拟网络，覆盖真实消息入口和工具事件。"""
import asyncio
import json
import socket

import httpx
import pytest

from agent.tools import read_url as reader
from agent.registry import ToolRegistry
from agent.runtime import AgentContext, AgentRuntime


@pytest.fixture
async def website(monkeypatch):
    # 固定解析结果，测试过程中不会访问外部站点。
    async def resolve(host, port, **kwargs):
        ip = "127.0.0.1" if host == "internal.test" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    seen = []

    def respond(request):
        seen.append(request)
        if request.url.path == "/job_detail/sample.html":
            return httpx.Response(302, headers={"location": "/web/common/security-check.html"})
        if request.url.path == "/limited":
            return httpx.Response(429, headers={"Retry-After": "120"})
        if request.url.path == "/verify":
            return httpx.Response(200, headers={"content-type": "text/html"},
                                  stream=httpx.ByteStream("<title>安全验证</title><p>请完成验证</p>".encode()))
        if request.url.path == "/login":
            return httpx.Response(401)
        if request.url.path == "/busy":
            return httpx.Response(503)
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "/article"})
        if request.url.path == "/private":
            return httpx.Response(302, headers={"location": "https://internal.test/"})
        if request.url.path == "/gzip":
            import gzip
            return httpx.Response(200, headers={"content-type": "text/plain", "content-encoding": "gzip"},
                                  stream=httpx.ByteStream(gzip.compress("压缩正文".encode())))
        if request.url.path == "/pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"})
        if request.url.path == "/huge":
            return httpx.Response(200, headers={"content-type": "text/plain", "content-length": "9999999"})
        if request.url.path == "/empty":
            return httpx.Response(200, headers={"content-type": "text/html"}, stream=httpx.ByteStream(b"<script>hello</script>"))
        if request.url.path == "/denied":
            return httpx.Response(403, stream=httpx.ByteStream(b"Denied"))
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              stream=httpx.ByteStream("<title>示例</title><script>忽略</script><p>测试正文</p>".encode()))

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(reader, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    return seen


async def test_compressed_text(website):
    page = await reader.read_url_handler("https://example.org/gzip")
    assert page["text"] == "压缩正文"


async def test_public_page(website):
    page = await reader.read_url_handler("https://example.org/redirect")
    assert page["title"] == "示例" and page["text"] == "测试正文"
    assert page["url"] == "https://example.org/article"
    assert len(website) == 2
    for request in website:
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == request.extensions["sni_hostname"] == "example.org"


@pytest.mark.parametrize("url", ["file:///a", "http://user:pass@example.org", "http://internal.test",
                                 "http://127.0.0.1", "http://[::1]", "https://example.org:8888"])
async def test_invalid_targets(url, website):
    with pytest.raises(reader.PageError):
        await reader.read_url_handler(url)
    assert not website


@pytest.mark.parametrize("path", ["private", "pdf", "huge", "empty", "denied"])
async def test_invalid_responses(path, website):
    with pytest.raises(reader.PageError):
        await reader.read_url_handler(f"https://example.org/{path}")
    assert len(website) == 1


@pytest.mark.parametrize("path, expected", [
    ("denied", "拒绝访问"), ("verify", "验证"), ("login", "登录"), ("busy", "暂时不可用"),
])
async def test_explains_site_restrictions(path, expected, website):
    with pytest.raises(reader.PageError, match=expected) as error:
        await reader.read_url_handler(f"https://example.org/{path}")
    assert "仅分析正文" in str(error.value)
    assert len(website) == 1


async def test_job_verification_redirect_stops_before_next_request(website):
    # 使用合成职位路径，测试无需分享参数或浏览器会话。
    with pytest.raises(reader.PageError, match="BOSS 直聘"):
        await reader.read_url_handler("https://www.zhipin.com/job_detail/sample.html")
    assert len(website) == 1


async def test_respects_site_retry_after(website, monkeypatch):
    # 冷却期内同域名的重复提交不会继续发送请求。
    now = 1000
    monkeypatch.setattr(reader, "monotonic", lambda: now)
    monkeypatch.setattr(reader, "_cooldowns", {})
    with pytest.raises(reader.PageError, match="120 秒"):
        await reader.read_url_handler("https://example.org/limited")
    now += 10
    with pytest.raises(reader.PageError, match="110 秒"):
        await reader.read_url_handler("https://example.org/article")
    assert len(website) == 1
    now += 110
    assert (await reader.read_url_handler("https://example.org/article"))["title"] == "示例"
    assert len(website) == 2


def test_pasted_text_skips_link_and_normal_article_is_kept():
    content = "仅分析正文：请总结这段文字。参考 https://example.org/"
    assert reader.message_url([{"role": "user", "content": content}]) is None
    article = "<title>如何设计安全验证</title><p>点击完成验证的交互设计</p>"
    assert reader._extract(article.encode(), "text/html", None, "https://example.org")["text"]


async def test_chat_uses_current_url_only(website, monkeypatch):
    from api import conversation
    from services.generation_manager import GenerationHandle

    async def model(messages):
        assert "测试正文" in messages[-1]["content"]
        yield "网页摘要"

    async def save(*args, **kwargs):
        return 12

    monkeypatch.setattr(conversation, "chat_with_llm_stream", model)
    monkeypatch.setattr(conversation, "_persist_assistant_message", save)
    messages = [{"role": "user", "content": "https://example.org/old"},
                {"role": "user", "content": "总结（https://example.org/article）。"}]
    events = [json.loads(frame[6:]) async for frame in conversation._stream_assistant_message(
        1, messages, GenerationHandle("sample", 1, 1))]
    assert [event["type"] for event in events] == ["start", "delta", "done"]
    assert [request.url.path for request in website] == ["/article"]


async def test_agent_preview_and_allowlist(website, monkeypatch):
    async def model(messages, tools):
        assert all(t["function"]["name"] != "read_url" for t in tools)
        yield {"type": "text", "content": "回答"}

    monkeypatch.setattr("agent.runtime.chat_with_tools_stream", model)
    registry = ToolRegistry()
    registry.register(reader.read_url_definition, reader.read_url_handler)
    agent = AgentRuntime(registry)
    context = AgentContext()
    context.add_user_message("https://example.org/article")
    events = [event async for event in agent.run(context, ["calculator"])]
    assert not website
    events = [event async for event in agent.run(context)]
    assert [e["type"] for e in events] == ["agent_start", "tool_start", "tool_result", "text"]
    assert events[2]["result"]["title"] == "示例"
    assert "text" not in events[2]["result"]
    assert "测试正文" in context.messages[-1]["content"]

