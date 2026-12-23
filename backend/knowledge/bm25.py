"""
BM25 关键词检索 —— 应用层轻量实现（jieba 分词 + Okapi BM25）。
===========================================================================
职责：
    1. 用 vector_store.list_kb_chunks 拉取指定知识库的全部 chunk 文本
    2. jieba 分词后按 (user_id, kb_id) 缓存词频与 BM25 统计量
    3. 对用户问题做关键词召回，返回与 similarity_search 同构的结果

缓存：
    - 进程内缓存，线程安全（检索运行在线程池）
    - 向量写入/删除后由 vector_store 调用 clear_cache() 失效
===========================================================================
"""
import logging
import math
import re
import threading
from collections import Counter
from typing import Any

from knowledge.vector_store import list_kb_chunks

logger = logging.getLogger(__name__)

# Okapi BM25 参数
_BM25_K1 = 1.5
_BM25_B = 0.75

# 极简停用词：仅过滤高频无意义词，避免误杀专业词
_STOPWORDS = frozenset({
    "的", "了", "是", "在", "和", "与", "及", "或", "等", "中", "为", "对",
    "也", "都", "就", "而", "被", "把", "从", "到", "这", "那", "有", "无",
    "吗", "呢", "啊", "请", "如何", "怎么", "什么",
})

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_jieba = None
_jieba_lock = threading.Lock()

_cache: dict[tuple[int, int], "_BM25Index"] = {}
_cache_lock = threading.Lock()


def _get_jieba():
    """惰性导入 jieba（首次导入加载词典，避免拖慢应用启动）。"""
    global _jieba
    if _jieba is None:
        with _jieba_lock:
            if _jieba is None:
                import jieba

                _jieba = jieba
    return _jieba


def tokenize(text: str) -> list[str]:
    """中文分词并归一化：jieba 搜索模式 + 小写 + 过滤空白/标点/停用词。"""
    if not text:
        return []
    jieba = _get_jieba()
    tokens: list[str] = []
    for token in jieba.lcut_for_search(text.lower()):
        token = token.strip()
        if token and token not in _STOPWORDS and _TOKEN_RE.fullmatch(token):
            tokens.append(token)
    return tokens


class _BM25Index:
    """单个知识库的 BM25 索引（chunk 列表 + 词频统计）。"""

    def __init__(self, chunks: list[dict[str, Any]]):
        self.chunks = chunks
        self.tf_list: list[Counter[str]] = []
        self.doc_lens: list[int] = []
        df: Counter[str] = Counter()
        for chunk in chunks:
            tokens = tokenize(chunk.get("content", ""))
            tf = Counter(tokens)
            self.tf_list.append(tf)
            self.doc_lens.append(len(tokens))
            df.update(tf.keys())
        self.df = df
        self.n = len(chunks)
        self.avgdl = (sum(self.doc_lens) / self.n) if self.n else 0.0

    def score(self, query_tokens: list[str]) -> list[float]:
        """对所有 chunk 计算 BM25 分数，返回与 chunks 等长的分数列表。"""
        if not self.n or not self.avgdl or not query_tokens:
            return [0.0] * self.n
        q_tf = Counter(query_tokens)
        idf = {
            term: math.log(
                1 + (self.n - self.df.get(term, 0) + 0.5) / (self.df.get(term, 0) + 0.5)
            )
            for term in q_tf
        }
        scores: list[float] = []
        for tf, dl in zip(self.tf_list, self.doc_lens):
            total = 0.0
            for term, qcount in q_tf.items():
                f = tf.get(term, 0)
                if not f:
                    continue
                denom = f + _BM25_K1 * (1 - _BM25_B + _BM25_B * dl / self.avgdl)
                total += qcount * idf[term] * (f * (_BM25_K1 + 1)) / denom
            scores.append(total)
        return scores


def _get_index(user_id: int, kb_id: int) -> _BM25Index:
    """获取知识库对应的 BM25 索引（未命中时从 Milvus 拉取并构建）。"""
    key = (user_id, kb_id)
    with _cache_lock:
        index = _cache.get(key)
        if index is None:
            index = _BM25Index(list_kb_chunks(user_id, kb_id))
            _cache[key] = index
        return index


def clear_cache() -> None:
    """清空全部 BM25 索引缓存（向量写入/删除后调用）。"""
    with _cache_lock:
        _cache.clear()


def keyword_search(
    question: str,
    user_id: int,
    kb_id: int,
    top_k: int,
) -> list[dict[str, Any]]:
    """
    BM25 关键词检索。

    Returns:
        按 keyword_score 降序、仅含 score > 0 的结果列表，字段与
        similarity_search 同构，额外带 keyword_score / coverage。
    """
    query_tokens = tokenize(question)
    if not query_tokens:
        return []

    index = _get_index(user_id, kb_id)
    if not index.n:
        return []

    scores = index.score(query_tokens)
    distinct_query = set(query_tokens)
    results: list[dict[str, Any]] = []
    for i, (chunk, score) in enumerate(zip(index.chunks, scores)):
        if score <= 0:
            continue
        matched = len(distinct_query & index.tf_list[i].keys())
        coverage = matched / len(distinct_query) if distinct_query else 0.0
        results.append({
            "content": chunk["content"],
            "document_id": chunk["document_id"],
            "chunk_index": chunk["chunk_index"],
            "page_number": chunk["page_number"],
            "keyword_score": float(score),
            "coverage": round(coverage, 4),
            "score": float(score),
        })

    results.sort(key=lambda r: r["keyword_score"], reverse=True)
    return results[:top_k]
