"""知识库检索增强测试：Markdown 加载、标题切分、BM25、RRF、重排与混合检索。"""
from pathlib import Path

from langchain_core.documents import Document

from knowledge.loaders import load_document


# ── Markdown 加载 ────────────────────────────────────────────────────


def _write_md(tmp_path: Path) -> Path:
    p = tmp_path / "guide.md"
    p.write_text(
        "# 安装\n\n介绍安装说明。\n\n"
        "## 环境要求\n\n- Python 3.10+\n\n"
        "```bash\n# 这是代码块注释，不是标题\necho hi\n```\n\n"
        "## 启动\n\n运行启动命令。\n",
        encoding="utf-8",
    )
    return p


def test_load_markdown_sections_and_heading_path(tmp_path):
    docs = load_document(_write_md(tmp_path), "md")
    assert len(docs) == 3
    assert [d.metadata.get("heading_path") for d in docs] == [
        "安装",
        "安装 > 环境要求",
        "安装 > 启动",
    ]
    assert all(d.metadata["page_number"] == -1 for d in docs)
    assert all(d.metadata["source"] == "guide.md" for d in docs)
    assert "介绍安装说明" in docs[0].page_content
    assert "Python 3.10+" in docs[1].page_content
    # 代码围栏内的 # 不应被当作标题拆分
    assert "# 这是代码块注释" in docs[1].page_content


def test_load_markdown_without_headers(tmp_path):
    p = tmp_path / "plain.md"
    p.write_text("只有正文，没有标题。", encoding="utf-8")
    docs = load_document(p, ".markdown")
    assert len(docs) == 1
    assert "heading_path" not in docs[0].metadata
    assert docs[0].metadata["page_number"] == -1


def test_load_markdown_empty(tmp_path):
    p = tmp_path / "empty.md"
    p.write_text("   \n", encoding="utf-8")
    assert load_document(p, "md") == []


def test_load_txt_still_works(tmp_path):
    p = tmp_path / "note.txt"
    p.write_text("普通文本", encoding="utf-8")
    docs = load_document(p, "txt")
    assert len(docs) == 1 and docs[0].page_content == "普通文本"


# ── 切分：标题路径注入 ──────────────────────────────────────────────


def test_chunker_injects_heading_path_and_pops_metadata():
    from knowledge.chunker import split_documents

    docs = [
        Document(
            page_content="Python 3.10+ 环境要求",
            metadata={"page_number": -1, "source": "a.md", "heading_path": "安装 > 环境要求"},
        ),
        Document(
            page_content="普通文本",
            metadata={"page_number": 1, "source": "b.txt"},
        ),
    ]
    chunks = split_documents(docs)
    assert len(chunks) == 2
    assert chunks[0].page_content == "安装 > 环境要求\nPython 3.10+ 环境要求"
    assert "heading_path" not in chunks[0].metadata
    assert chunks[1].page_content == "普通文本"
    assert [c.metadata["chunk_index"] for c in chunks] == [0, 1]


# ── 上传白名单 ──────────────────────────────────────────────────────


def test_document_api_allows_markdown():
    from api import document as document_api

    assert "md" in document_api.KB_ALLOWED_EXTENSIONS


# ── 向量库：list_kb_chunks 与 BM25 缓存失效 ──────────────────────────


def test_list_kb_chunks_filters_kb_and_maps_rows(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from knowledge import vector_store

    query = Mock(
        return_value=[
            {"text": "内容A", "document_id": 7, "chunk_index": 10, "page_number": 2},
            {"text": "", "document_id": 7, "chunk_index": 11, "page_number": 2},
        ]
    )
    monkeypatch.setattr(
        vector_store, "_get_pymilvus_client", lambda: SimpleNamespace(query=query)
    )
    rows = vector_store.list_kb_chunks(99, 5)
    assert rows == [
        {"content": "内容A", "document_id": 7, "chunk_index": 10, "page_number": 2}
    ]
    kwargs = query.call_args.kwargs
    assert kwargs["filter"] == "user_id == 99 and kb_id == 5"
    assert kwargs["output_fields"] == [
        "text",
        "document_id",
        "chunk_index",
        "page_number",
    ]
    assert kwargs["limit"] == 16384


def test_add_and_delete_clear_bm25_cache(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock, Mock

    from knowledge import bm25, vector_store

    store = MagicMock()
    monkeypatch.setattr(vector_store, "get_vector_store", lambda: store)
    client = SimpleNamespace(delete=Mock())
    monkeypatch.setattr(vector_store, "_get_pymilvus_client", lambda: client)
    cleared: list[int] = []
    monkeypatch.setattr(bm25, "clear_cache", lambda: cleared.append(1))

    docs = [Document(page_content="x", metadata={"user_id": 1, "kb_id": 2})]
    vector_store.add_documents(docs)
    vector_store.delete_by_document(5)
    vector_store.delete_by_knowledge_base(2)
    assert len(cleared) == 3


# ── BM25 关键词检索 ─────────────────────────────────────────────────


def _fake_chunks():
    return [
        {
            "content": "前端性能优化包括减少重排和避免长任务",
            "document_id": 1,
            "chunk_index": 0,
            "page_number": 1,
        },
        {
            "content": "数据库事务隔离级别与索引设计",
            "document_id": 1,
            "chunk_index": 1,
            "page_number": 2,
        },
        {
            "content": "无关的天气说明",
            "document_id": 2,
            "chunk_index": 0,
            "page_number": -1,
        },
    ]


def test_bm25_keyword_search_ranks_matching_chunk(monkeypatch):
    from knowledge import bm25

    bm25.clear_cache()
    monkeypatch.setattr(bm25, "list_kb_chunks", lambda uid, kid: _fake_chunks())
    hits = bm25.keyword_search("数据库索引", 1, 2, top_k=3)
    assert hits and hits[0]["chunk_index"] == 1
    assert hits[0]["keyword_score"] > 0
    assert 0 < hits[0]["coverage"] <= 1


def test_bm25_returns_empty_for_blank_or_unmatched(monkeypatch):
    from knowledge import bm25

    bm25.clear_cache()
    monkeypatch.setattr(bm25, "list_kb_chunks", lambda uid, kid: _fake_chunks())
    assert bm25.keyword_search("   ", 1, 2, top_k=3) == []
    assert bm25.keyword_search("量子纠缠", 1, 2, top_k=3) == []


def test_bm25_cache_reuse_and_clear(monkeypatch):
    from knowledge import bm25

    bm25.clear_cache()
    calls: list[int] = []

    def fake_list(uid, kid):
        calls.append(1)
        return _fake_chunks()

    monkeypatch.setattr(bm25, "list_kb_chunks", fake_list)
    bm25.keyword_search("数据库", 1, 2, top_k=3)
    bm25.keyword_search("前端", 1, 2, top_k=3)
    assert len(calls) == 1
    bm25.clear_cache()
    bm25.keyword_search("数据库", 1, 2, top_k=3)
    assert len(calls) == 2


# ── 重排（CrossEncoder 封装与降级）──────────────────────────────────


class _FakeModel:
    def __init__(self, scores=None, error=None):
        self.scores = scores
        self.error = error
        self.calls = []

    def predict(self, pairs, batch_size=8, show_progress_bar=False):
        self.calls.append(pairs)
        if self.error:
            raise self.error
        return self.scores


def test_rerank_scores_and_sorts(monkeypatch):
    from knowledge import reranker

    monkeypatch.setattr(reranker, "_model", _FakeModel([0.2, 0.9]))
    cands = [
        {"content": "a", "document_id": 1, "chunk_index": 0, "page_number": 1, "score": 0.5},
        {"content": "b", "document_id": 1, "chunk_index": 1, "page_number": 2, "score": 0.5},
    ]
    out = reranker.rerank("q", cands)
    assert out is not None
    assert [c["chunk_index"] for c in out] == [1, 0]
    assert out[0]["rerank_score"] == 0.9 and out[0]["score"] == 0.9
    assert out[1]["rerank_score"] == 0.2 and out[1]["score"] == 0.2


def test_rerank_returns_none_when_model_unavailable(monkeypatch):
    from knowledge import reranker

    monkeypatch.setattr(reranker, "_model", None)
    monkeypatch.setattr(reranker, "_model_failed", True)
    assert reranker.rerank("q", [{"content": "a"}]) is None


def test_rerank_returns_none_on_predict_error(monkeypatch):
    from knowledge import reranker

    monkeypatch.setattr(reranker, "_model", _FakeModel(error=RuntimeError("boom")))
    assert reranker.rerank("q", [{"content": "a"}]) is None


def test_load_model_passes_cache_dir(monkeypatch):
    from knowledge import reranker

    monkeypatch.setattr(reranker, "_model", None)
    monkeypatch.setattr(reranker, "_model_failed", False)
    captured: dict = {}
    fake = _FakeModel()

    def fake_build(model_name, cache_dir, local_files_only):
        captured.update(
            model_name=model_name,
            cache_dir=cache_dir,
            local_files_only=local_files_only,
        )
        return fake

    monkeypatch.setattr(reranker, "_build", fake_build)
    monkeypatch.setattr(reranker.settings, "rerank_model_name", "BAAI/bge-reranker-base")
    monkeypatch.setattr(reranker.settings, "reranker_cache_dir", "D:/tmp/cache")
    try:
        assert reranker._load_model() is fake
        assert captured == {
            "model_name": "BAAI/bge-reranker-base",
            "cache_dir": "D:/tmp/cache",
            "local_files_only": True,
        }
    finally:
        monkeypatch.setattr(reranker, "_model", None)
        monkeypatch.setattr(reranker, "_model_failed", False)


# ── 混合检索编排（RRF + 重排 + 降级）────────────────────────────────


def _dense_result(score=0.8, chunk_index=0, document_id=1):
    return {
        "content": f"dense-{chunk_index}",
        "document_id": document_id,
        "chunk_index": chunk_index,
        "page_number": 1,
        "score": score,
    }


def _keyword_result(chunk_index=1, document_id=1):
    return {
        "content": f"kw-{chunk_index}",
        "document_id": document_id,
        "chunk_index": chunk_index,
        "page_number": 1,
        "keyword_score": 3.2,
        "coverage": 0.6,
        "score": 3.2,
    }


def _patch_hybrid_settings(monkeypatch, retrieval):
    monkeypatch.setattr(retrieval.settings, "hybrid_enabled", True)
    monkeypatch.setattr(retrieval.settings, "rerank_enabled", True)
    monkeypatch.setattr(retrieval.settings, "retrieval_top_k", 5)
    monkeypatch.setattr(retrieval.settings, "hybrid_candidate_k", 20)
    monkeypatch.setattr(retrieval.settings, "rerank_candidate_k", 10)
    monkeypatch.setattr(retrieval.settings, "retrieval_score_threshold", 0.3)
    monkeypatch.setattr(retrieval.settings, "rerank_score_threshold", 0.3)
    monkeypatch.setattr(retrieval.settings, "rrf_k", 60)
    monkeypatch.setattr(retrieval.settings, "rrf_dense_weight", 1.0)
    monkeypatch.setattr(retrieval.settings, "rrf_keyword_weight", 1.0)


def test_retrieval_hybrid_merges_rrf_and_reranks(monkeypatch):
    from knowledge import retrieval

    _patch_hybrid_settings(monkeypatch, retrieval)
    monkeypatch.setattr(retrieval.settings, "retrieval_top_k", 2)
    monkeypatch.setattr(
        retrieval,
        "similarity_search",
        lambda **kw: [_dense_result(0.8, 0), _dense_result(0.2, 2)],
    )
    monkeypatch.setattr(
        retrieval.bm25,
        "keyword_search",
        lambda *a, **kw: [_keyword_result(1), _keyword_result(0)],
    )
    called: dict = {}

    def fake_rerank(q, candidates):
        called["keys"] = [(c["document_id"], c["chunk_index"]) for c in candidates]
        out = []
        for c in candidates:
            s = 0.9 if c["chunk_index"] == 1 else 0.1
            out.append({**c, "rerank_score": s, "score": s})
        return sorted(out, key=lambda x: x["rerank_score"], reverse=True)

    monkeypatch.setattr(retrieval.reranker, "rerank", fake_rerank)

    results = retrieval.retrieve("测试问题", 1, 2)
    assert called["keys"] == [(1, 0), (1, 1)]
    assert [r["chunk_index"] for r in results] == [1]
    r = results[0]
    assert r["rerank_score"] == 0.9 and r["score"] == 0.9
    assert r["vector_score"] is None and r["keyword_score"] == 3.2
    assert r["document_id"] == 1 and r["page_number"] == 1


def test_retrieval_disables_hybrid(monkeypatch):
    from knowledge import retrieval

    monkeypatch.setattr(retrieval.settings, "hybrid_enabled", False)
    monkeypatch.setattr(retrieval.settings, "retrieval_top_k", 5)
    monkeypatch.setattr(retrieval.settings, "retrieval_score_threshold", 0.3)
    calls: list[dict] = []

    def fake_search(**kw):
        calls.append(kw)
        return [_dense_result(0.9, 0), _dense_result(0.1, 1)]

    monkeypatch.setattr(retrieval, "similarity_search", fake_search)
    monkeypatch.setattr(
        retrieval.bm25,
        "keyword_search",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call bm25")),
    )
    monkeypatch.setattr(
        retrieval.reranker,
        "rerank",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call rerank")),
    )

    results = retrieval.retrieve("q", 1, 2)
    assert len(results) == 1 and results[0]["chunk_index"] == 0
    assert calls and calls[0]["top_k"] == 5


def test_retrieval_keyword_error_falls_back_to_dense(monkeypatch):
    from knowledge import retrieval

    _patch_hybrid_settings(monkeypatch, retrieval)
    monkeypatch.setattr(retrieval, "similarity_search", lambda **kw: [_dense_result(0.8, 0)])
    monkeypatch.setattr(
        retrieval.bm25,
        "keyword_search",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("bm25 down")),
    )
    monkeypatch.setattr(
        retrieval.reranker,
        "rerank",
        lambda q, c: [{**x, "rerank_score": 0.8, "score": 0.8} for x in c],
    )

    results = retrieval.retrieve("q", 1, 2)
    assert len(results) == 1 and results[0]["vector_score"] == 0.8


def test_retrieval_rerank_failure_uses_fallback_scores(monkeypatch):
    from knowledge import retrieval

    _patch_hybrid_settings(monkeypatch, retrieval)
    monkeypatch.setattr(retrieval, "similarity_search", lambda **kw: [_dense_result(0.8, 0)])
    monkeypatch.setattr(
        retrieval.bm25, "keyword_search", lambda *a, **kw: [_keyword_result(1)]
    )
    monkeypatch.setattr(retrieval.reranker, "rerank", lambda q, c: None)

    results = retrieval.retrieve("q", 1, 2)
    by_idx = {r["chunk_index"]: r for r in results}
    assert set(by_idx) == {0, 1}
    assert by_idx[0]["score"] == 0.8  # 有向量分用向量分
    assert by_idx[1]["score"] == 0.6  # 仅关键词命中用 coverage
    assert all(r["rerank_score"] is None for r in results)
