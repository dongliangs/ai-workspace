import asyncio
import json
from types import SimpleNamespace

import pytest

from benchmarking.datasets import SUITES, RAG_DOCUMENTS
from benchmarking.scoring import score_agent, score_rag, summarize


def test_versioned_cases_have_valid_gold_references():
    assert len(SUITES["rag"].cases) >= 8
    assert len(SUITES["agent"].cases) >= 6
    document_ids = {doc.id for doc in RAG_DOCUMENTS}
    for suite in SUITES.values():
        assert suite.version
        assert len({case.id for case in suite.cases}) == len(suite.cases)
    for case in SUITES["rag"].cases:
        assert set(case.relevant) <= document_ids
        assert bool(case.answers) == bool(case.relevant)


def test_rag_scores_retrieval_answer_and_citations_independently():
    case = SUITES["rag"].cases[0]
    first_gold = case.relevant[0]
    answer = json.dumps({"answer": case.answers[0], "citations": [1, 2], "abstain": False})
    result = score_rag(case, [first_gold, 999999], answer, k=5)
    assert result["metrics"]["recall_at_k"]["value"] == 1.0
    assert result["metrics"]["precision_at_k"]["value"] == 0.2
    assert result["metrics"]["citation_precision"]["value"] == 0.5
    assert result["metrics"]["grounded_answer"]["value"] == 0.0


def test_rag_does_not_count_failed_calls_as_correct_refusals():
    case = next(case for case in SUITES["rag"].cases if not case.relevant)
    valid = score_rag(case, [], '{"answer":"","citations":[],"abstain":true}', k=5)
    assert valid["metrics"]["abstention_accuracy"]["value"] == 1
    assert valid["metrics"]["recall_at_k"]["value"] is None
    assert score_rag(case, [], "", k=5)["status"] == "failed"
    summary = summarize("rag", [valid, {"status": "error", "metrics": {}}])
    assert summary["metrics"]["case_pass_rate"]["value"] == 0.5


def test_agent_detects_wrong_parameters_and_unnecessary_calls():
    case = SUITES["agent"].cases[0]
    expected = case.steps[0]
    call = {"name": expected.name, "arguments": expected.arguments,
            "status": "success", "result": expected.output}
    answer = json.dumps({"answer": case.answer}, ensure_ascii=False)
    assert score_agent(case, [call], answer)["status"] == "passed"
    result = score_agent(case, [dict(call, arguments={}), call], answer)
    assert result["status"] == "failed"
    assert result["metrics"]["task_success"]["value"] == 1
    assert result["metrics"]["tool_precision"]["value"] == 0.5
    assert result["metrics"]["tool_recall"]["value"] == 1


@pytest.mark.asyncio
async def test_runner_grades_real_calculator_events(monkeypatch):
    from agent import runtime
    from benchmarking.runner import run_agent

    async def mock_model(messages, tools):
        assert {tool["function"]["name"] for tool in tools} == {"calculator", "knowledge_search"}
        if messages[-1]["role"] == "tool":
            yield {"type": "text", "content": '{"answer":240}'}
        else:
            yield {"type": "text", "content": "计算中"}
            yield {"type": "tool_call_delta", "index": 0, "id": "fixture",
                   "name": "calculator", "arguments": '{"expression":"(37+23)*4"}'}

    monkeypatch.setattr(runtime, "chat_with_tools_stream", mock_model)
    result = await run_agent(SUITES["agent"].cases[0])
    assert result["status"] == "passed"
    assert result["actual"]["calls"][0]["result"]["result"] == 240


@pytest.mark.asyncio
async def test_rag_runner_constructs_numbered_context_and_scores_returned_citations(monkeypatch):
    from benchmarking import runner

    async def retrieve(query, k):
        assert query == SUITES["rag"].cases[0].question
        return [{"document_id": 1, "content": RAG_DOCUMENTS[0].text, "score": 0.9}]

    async def mock_model(messages):
        assert "[1] 来源: 差旅报销" in messages[1]["content"]
        assert "15 个自然日" in messages[1]["content"]
        yield '{"answer":"15","citations":[1],"abstain":false}'

    monkeypatch.setattr(runner, "_retrieve", retrieve)
    monkeypatch.setattr(runner, "chat_with_llm_stream", mock_model)
    result = await runner.run_rag(SUITES["rag"].cases[0])
    assert result["status"] == "passed"
    assert result["metrics"]["grounded_answer"]["value"] == 1


@pytest.mark.asyncio
async def test_http_batches_persist_partial_progress_and_isolate_reports(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from api.benchmarking import router
    from benchmarking import runs
    from core.security import get_current_user

    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'benchmarks.sqlite').as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(runs, "AsyncSessionLocal", factory)
    monkeypatch.setattr(runs, "_active_task", None)
    started = asyncio.Event()
    release = asyncio.Event()

    async def evaluate(case):
        if case.id == "rag-02":
            started.set()
            await release.wait()
            raise RuntimeError("model failure")
        answer = json.dumps({"answer": case.answers[0] if case.answers else "",
                             "citations": list(range(1, len(case.relevant) + 1)),
                             "abstain": not case.answers})
        return score_rag(case, list(case.relevant), answer, k=5)

    monkeypatch.setattr(runs, "run_rag", evaluate)
    async with engine.begin() as connection:
        await connection.run_sync(runs.BenchmarkRun.__table__.create)
    app = FastAPI()
    app.include_router(router)
    account = SimpleNamespace(id=4)
    app.dependency_overrides[get_current_user] = lambda: account
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://benchmark") as client:
            response = await client.post("/benchmarks/runs", json={"mode": "rag"})
            assert response.status_code == 202
            assert response.json()["data"]["status"] == "running"
            run_id = response.json()["data"]["id"]
            url = f"/benchmarks/runs/{run_id}"
            await asyncio.wait_for(started.wait(), 5)
            assert (await client.post("/benchmarks/runs", json={"mode": "agent"})).status_code == 409
            assert (await client.get(url)).json()["data"]["summary"]["processed"] == 1
            release.set()
            await asyncio.wait_for(runs._active_task, 5)
            await engine.dispose()
            report = (await client.get(url)).json()["data"]
            assert report["status"] == "completed"
            assert report["summary"]["processed"] == 10
            assert report["summary"]["errors"] == 1
            assert report["summary"]["metrics"]["case_pass_rate"]["value"] == 0.9
            assert report["cases"][1]["status"] == "error"
            assert (await client.get("/benchmarks/runs")).json()["data"][0]["id"] == run_id
            account.id = 5
            assert (await client.get("/benchmarks/runs")).json()["data"] == []
            assert (await client.get(url)).status_code == 404
    finally:
        await runs.stop_active_run()
        await engine.dispose()
