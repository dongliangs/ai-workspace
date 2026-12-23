"""
检索服务 —— 混合检索（向量召回 + BM25 关键词召回 → RRF 融合 → CrossEncoder 重排）。
===========================================================================
链路：
    向量召回（Milvus 相似度检索，沿用 retrieval_score_threshold 预过滤）
      +
    BM25 关键词召回（knowledge/bm25.py，jieba 分词）
      ↓ RRF 融合去重（key: document_id + chunk_index）
    截取 rerank_candidate_k 条候选
      ↓
    CrossEncoder 重排（knowledge/reranker.py）→ rerank_score_threshold 过滤
      ↓
    取 top_k

降级：
    - hybrid_enabled=False：退回纯向量检索（改造前行为）
    - 关键词召回异常：记录日志，仅用向量结果继续
    - 重排不可用/关闭：保留 RRF 顺序，按向量分或关键词覆盖率作为 score 过滤

不做的事：
    - 不调用 LLM（由 rag_service 负责）
    - 不做权限校验（由上层 service 负责）
===========================================================================
"""
import logging
from typing import Any
from langchain_milvus import Milvus

from core.config import settings
from knowledge import bm25, reranker
from knowledge.vector_store import similarity_search

logger = logging.getLogger(__name__)


def _merge_record(item: dict[str, Any]) -> dict[str, Any]:
    """构造 RRF 融合记录的初始结构。"""
    return {
        "content": item["content"],
        "document_id": item["document_id"],
        "chunk_index": item["chunk_index"],
        "page_number": item.get("page_number", -1),
        "vector_score": None,
        "keyword_score": None,
        "coverage": 0.0,
        "rrf_score": 0.0,
    }


def _rrf_fuse(
    dense: list[dict[str, Any]],
    keyword: list[dict[str, Any]],
    k: int,
    dense_weight: float,
    keyword_weight: float,
) -> list[dict[str, Any]]:
    """RRF 融合两路召回结果，按 (document_id, chunk_index) 去重。"""
    merged: dict[tuple[int, int], dict[str, Any]] = {}

    for rank, item in enumerate(dense, start=1):
        key = (item["document_id"], item["chunk_index"])
        record = merged.setdefault(key, _merge_record(item))
        record["vector_score"] = float(item.get("score", 0.0))
        record["rrf_score"] += dense_weight / (k + rank)

    for rank, item in enumerate(keyword, start=1):
        key = (item["document_id"], item["chunk_index"])
        record = merged.setdefault(key, _merge_record(item))
        record["keyword_score"] = float(
            item.get("keyword_score", item.get("score", 0.0))
        )
        record["coverage"] = float(item.get("coverage", 0.0))
        record["rrf_score"] += keyword_weight / (k + rank)

    return sorted(merged.values(), key=lambda r: r["rrf_score"], reverse=True)


def _apply_fallback_scores(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """重排不可用时的降级打分：有向量分用向量分，否则用关键词覆盖率。"""
    results: list[dict[str, Any]] = []
    for candidate in candidates:
        vector_score = candidate.get("vector_score")
        score = (
            vector_score if vector_score is not None else candidate.get("coverage", 0.0)
        )
        results.append({**candidate, "score": float(score), "rerank_score": None})
    return results


def retrieve(
    question: str,
    user_id: int,
    kb_id: int,
    top_k: int | None = None,
    store: Milvus | None = None,
) -> list[dict[str, Any]]:
    """
    检索与问题最相关的知识片段（混合检索 + 重排，异常自动降级）。

    Args:
        question: 用户问题
        user_id:  用户 ID
        kb_id:    知识库 ID
        top_k:    返回条数，默认用配置值

    Returns:
        检索结果列表（最终相关性分降序）。每条含
        content / document_id / chunk_index / page_number / score，
        以及 vector_score / keyword_score / rrf_score / rerank_score（调试用）。
    """
    top_k = top_k or settings.retrieval_top_k
    threshold = settings.retrieval_score_threshold

    # 关闭混合检索：保持改造前的纯向量检索行为
    if not settings.hybrid_enabled:
        results = similarity_search(
            query=question, user_id=user_id, kb_id=kb_id, top_k=top_k
        )
        filtered = [r for r in results if r["score"] >= threshold]
        logger.info(
            "检索完成(纯向量): question='%s...', kb_id=%d, 原始=%d, 过滤后=%d",
            question[:50], kb_id, len(results), len(filtered),
        )
        return filtered

    # 1. 向量召回（沿用阈值预过滤）
    dense_results = similarity_search(
        query=question,
        user_id=user_id,
        kb_id=kb_id,
<<<<<<< HEAD
        top_k=top_k or settings.retrieval_top_k,
        store=store,
=======
        top_k=settings.hybrid_candidate_k,
>>>>>>> v0.3-Rag
    )
    dense = [r for r in dense_results if r["score"] >= threshold]

    # 2. BM25 关键词召回（失败降级为仅向量结果）
    keyword: list[dict[str, Any]] = []
    try:
        keyword = bm25.keyword_search(
            question, user_id, kb_id, settings.hybrid_candidate_k
        )
    except Exception:
        logger.exception("BM25 关键词召回失败，降级为纯向量结果 kb_id=%d", kb_id)

    # 3. RRF 融合并截取重排候选
    fused = _rrf_fuse(
        dense,
        keyword,
        k=settings.rrf_k,
        dense_weight=settings.rrf_dense_weight,
        keyword_weight=settings.rrf_keyword_weight,
    )
    candidates = fused[: settings.rerank_candidate_k]

    # 4. 重排（不可用/关闭时保留 RRF 顺序并降级打分）
    reranked = None
    if settings.rerank_enabled:
        try:
            reranked = reranker.rerank(question, candidates)
        except Exception:
            logger.exception("重排失败，降级为 RRF 排序 kb_id=%d", kb_id)

    if reranked is not None:
        filtered = [r for r in reranked if r["score"] >= settings.rerank_score_threshold]
    else:
        filtered = [
            r for r in _apply_fallback_scores(candidates) if r["score"] >= threshold
        ]

    filtered = filtered[:top_k]
    logger.info(
        "检索完成(混合): question='%s...', kb_id=%d, 向量=%d, 关键词=%d, 融合=%d, 重排=%s, 最终=%d",
        question[:50],
        kb_id,
        len(dense),
        len(keyword),
        len(fused),
        "on" if reranked is not None else "off",
        len(filtered),
    )
    return filtered
