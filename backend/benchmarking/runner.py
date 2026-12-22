"""Run the real model and ReAct loop against fixtures isolated from user content."""
import re
from contextlib import aclosing
from functools import lru_cache

from langchain_core.documents import Document
from langchain_milvus import Milvus

from agent.prompts import SYSTEM_PROMPT
from agent.registry import ToolRegistry
from agent.runtime import AgentContext, AgentRuntime
from agent.tools.calculator import calculator_definition, calculator_handler
from agent.tools.knowledge_search import knowledge_search_definition
from benchmarking.datasets import AgentCase, RAG_DOCUMENTS, RagCase
from benchmarking.scoring import score_agent, score_rag
from core.async_execution import run_index_sync, run_retrieval_sync
from core.config import settings
from knowledge.prompts import RAG_SYSTEM_PROMPT, build_rag_context
from knowledge.retrieval import retrieve
from knowledge.vector_store import make_vector_store
from services.llm_service import chat_with_llm_stream
from services.run_metrics import RunMetrics, current_metrics

DOCUMENT_NAMES = {doc.id: doc.title for doc in RAG_DOCUMENTS}
RAG_FORMAT = '仅输出 JSON 对象 {"answer":"简短答案","citations":[1],"abstain":false}。缺少足够证据时，answer 为 ""，citations 为 []，abstain 为 true。'
AGENT_FORMAT = '最终仅输出 JSON 对象 {"answer":"任务要求的结果"}，不要添加说明。'


@lru_cache(maxsize=1)
def _benchmark_index() -> Milvus:
    collection = f"{settings.milvus_collection_name}_benchmark"
    vector_store = make_vector_store(collection, drop_old=True)
    vector_store.add_documents([
        Document(page_content=doc.text, metadata={
            "user_id": 0, "kb_id": 0, "document_id": doc.id, "chunk_index": 0, "page_number": -1,
        })
        for doc in RAG_DOCUMENTS
    ])
    return vector_store


async def _retrieve(query: str, k: int) -> list[dict]:
    index = await run_index_sync(_benchmark_index)
    return await run_retrieval_sync(retrieve, query, 0, 0, k, index)


async def _knowledge_search(question: str) -> dict:
    chunks = await _retrieve(question[:400], settings.retrieval_top_k)
    return {"found": bool(chunks), "fragments": [
        {**chunk, "filename": DOCUMENT_NAMES[chunk["document_id"]]} for chunk in chunks
    ]}


async def _calculator(expression: str) -> dict:
    # The benchmark only needs bounded arithmetic on synthetic input.
    expression = expression.strip()
    if (len(expression) > 64 or "**" in expression
            or not re.fullmatch(r"[0-9.,()+*/ -]+|round\([0-9.]+, ?[0-9]\)", expression)):
        raise ValueError("评测计算器仅支持有限长度的基础算术")
    return await calculator_handler(expression)


def _registry() -> ToolRegistry:
    tools = ToolRegistry()
    tools.register(calculator_definition, _calculator)
    tools.register(knowledge_search_definition, _knowledge_search)
    return tools


async def run_rag(case: RagCase) -> dict:
    k = settings.retrieval_top_k
    chunks = await _retrieve(case.question, k)
    if not chunks:
        raw = '{"answer":"","citations":[],"abstain":true}'
    else:
        context = build_rag_context(chunks, DOCUMENT_NAMES)
        messages = [
            {"role": "system", "content": RAG_SYSTEM_PROMPT + "\n" + RAG_FORMAT},
            {"role": "user", "content": f"检索资料：\n{context}\n\n---\n\n用户问题：{case.question}"},
        ]
        parts = []
        async with aclosing(chat_with_llm_stream(messages)) as stream:
            async for text in stream:
                parts.append(text)
        raw = "".join(parts)
    return score_rag(case, [chunk["document_id"] for chunk in chunks], raw, k)


async def run_agent(case: AgentCase) -> dict:
    context = AgentContext(SYSTEM_PROMPT)
    context.add_user_message(f"{case.task}\n\n{AGENT_FORMAT}")
    calls = []
    parts = []
    metrics = RunMetrics("agent")
    token = current_metrics.set(metrics)
    try:
        async with aclosing(AgentRuntime(_registry()).run(context)) as stream:
            async for event in stream:
                kind = event["type"]
                if kind == "error":
                    raise RuntimeError("Agent generation failed")
                if kind == "text":
                    parts.append(event["content"])
                elif kind == "tool_start":
                    parts.clear()
                    calls.append({"name": event["tool"], "arguments": event["arguments"]})
                elif kind == "tool_result":
                    calls[-1].update(status=event["status"], result=event["result"])
    finally:
        current_metrics.reset(token)
    return score_agent(case, calls, "".join(parts), limit_hit=metrics.limit_hit)
