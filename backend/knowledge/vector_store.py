"""
向量存储适配层 —— 基于 LangChain Milvus 集成。
===========================================================================
使用 langchain-milvus 的 Milvus 类封装 Milvus-lite（本地嵌入式）。

LangChain VectorStore 接口：
    add_documents(docs)                             → 写入（自动向量化）
    similarity_search_with_score(query, k, expr)    → 检索（自动向量化 + metadata filter）

删除操作（pymilvus 直接调用，LangChain 不支持 expr 删除）：
    delete_by_document(document_id)
    delete_by_knowledge_base(kb_id)
===========================================================================
"""
import logging
import threading
from typing import Any

from langchain_core.documents import Document
from langchain_milvus import Milvus
from pymilvus import MilvusClient

from core.config import settings
from knowledge.embedding import get_embeddings

logger = logging.getLogger(__name__)

_vector_store: Milvus | None = None
_pymilvus_client: MilvusClient | None = None
# 这两个客户端都可能被线程池并发初始化，需要分别加锁。
_vector_store_lock = threading.Lock()
_pymilvus_client_lock = threading.Lock()


class _LazyEmbeddings:
    """
    延迟加载的 Embeddings 代理。

    实现 LangChain Embeddings 接口，首次实际调用 embed_* 时才加载模型。
    传给 Milvus 构造函数，避免应用启动（init_collection）时触发模型下载。
    模型（~95MB）在第一次上传文档或检索时才从 HF 镜像加载。
    """

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return get_embeddings().embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        return get_embeddings().embed_query(text)


def make_vector_store(collection_name: str, *, drop_old: bool = False) -> Milvus:
    return Milvus(
        embedding_function=_LazyEmbeddings(),
        collection_name=collection_name,
        connection_args={"uri": settings.milvus_db_path},
        auto_id=True,
        drop_old=drop_old,
        index_params={"metric_type": "IP", "index_type": "FLAT"},
    )


def get_vector_store() -> Milvus:
    """获取 LangChain Milvus VectorStore 单例。"""
    global _vector_store
    if _vector_store is None:
        # 双检锁确保并发请求只会创建一个 Milvus VectorStore。
        with _vector_store_lock:
            if _vector_store is None:
                logger.info(
                    "初始化 LangChain Milvus, db=%s",
                    settings.milvus_db_path,
                )
                _vector_store = make_vector_store(settings.milvus_collection_name)
                logger.info("LangChain Milvus VectorStore 初始化完成")
    return _vector_store


def _get_pymilvus_client() -> MilvusClient:
    """获取 pymilvus 客户端单例（用于 expr 删除操作）。"""
    global _pymilvus_client
    if _pymilvus_client is None:
        # 删除操作也可能并发触发，避免重复创建底层客户端。
        with _pymilvus_client_lock:
            if _pymilvus_client is None:
                _pymilvus_client = MilvusClient(settings.milvus_db_path)
    return _pymilvus_client


def init_collection() -> None:
    """初始化 collection（获取 VectorStore 实例，集合在首次写入时自动创建）。"""
    get_vector_store()


def add_documents(docs: list[Document]) -> int:
    """
    批量写入 LangChain Document 到向量库（自动向量化）。

    每个 Document 的 page_content 为文本内容，
    metadata 中的 user_id/kb_id/document_id 用于过滤和删除。

    Returns:
        写入条数
    """
    if not docs:
        return 0
    get_vector_store().add_documents(docs)
    _clear_bm25_cache()
    logger.info("写入 %d 条向量", len(docs))
    return len(docs)


def similarity_search(
    query: str,
    user_id: int,
    kb_id: int,
    top_k: int | None = None,
    *,
    store: Milvus | None = None,
) -> list[dict[str, Any]]:
    """
    相似度检索（LangChain 自动向量化 + expr filter）。

    Args:
        query:   用户查询文本（VectorStore 自动调 embed_query 向量化）
        user_id: 用户 ID（权限过滤）
        kb_id:   知识库 ID（范围过滤）
        top_k:   返回条数

    Returns:
        检索结果列表，每条含 content / document_id / chunk_index / page_number / score
    """
    k = top_k or settings.retrieval_top_k
    expr = f"user_id == {user_id} and kb_id == {kb_id}"

    vector_store = store if store is not None else get_vector_store()
    results = vector_store.similarity_search_with_score(
        query, k=k, expr=expr
    )

    output = []
    for doc, score in results:
        output.append({
            "content": doc.page_content,
            "document_id": doc.metadata.get("document_id", 0),
            "chunk_index": doc.metadata.get("chunk_index", 0),
            "page_number": doc.metadata.get("page_number", -1),
            "score": float(score),
        })

    return output


def list_kb_chunks(user_id: int, kb_id: int, limit: int = 16384) -> list[dict[str, Any]]:
    """
    拉取知识库全部 chunk 文本（供 BM25 关键词检索使用）。

    返回结构与 similarity_search 同构（不含向量分数）。
    """
    rows = _get_pymilvus_client().query(
        collection_name=settings.milvus_collection_name,
        filter=f"user_id == {user_id} and kb_id == {kb_id}",
        output_fields=["text", "document_id", "chunk_index", "page_number"],
        limit=limit,
    )
    return [
        {
            "content": row.get("text", ""),
            "document_id": int(row.get("document_id", 0)),
            "chunk_index": int(row.get("chunk_index", 0)),
            "page_number": int(row.get("page_number", -1)),
        }
        for row in rows
        if row.get("text")
    ]


def _clear_bm25_cache() -> None:
    """向量写入/删除后使 BM25 关键词索引缓存失效（延迟导入避免循环依赖）。"""
    from knowledge import bm25

    bm25.clear_cache()


def read_chunk_page(user_id: int, kb_id: int, document_id: int, start: int, count: int):
    """按当前用户和文档读取原始分块，不经相似度筛选。"""
    rows = _get_pymilvus_client().query(
        collection_name=settings.milvus_collection_name,
        filter=(f"user_id == {user_id} and kb_id == {kb_id} and document_id == {document_id} "
                f"and chunk_index >= {start} and chunk_index < {start + count}"),
        output_fields=["chunk_index", "text"],
        limit=count,
    )
    return sorted(
        ({"index": int(row["chunk_index"]), "text": row["text"]} for row in rows),
        key=lambda chunk: chunk["index"],
    )


def delete_by_document(document_id: int) -> None:
    """删除指定文档的所有向量（pymilvus expr 删除）。"""
    _get_pymilvus_client().delete(
        collection_name=settings.milvus_collection_name,
        filter=f"document_id == {document_id}",
    )
    _clear_bm25_cache()
    logger.info("已删除 document_id=%d 的所有向量", document_id)


def delete_by_knowledge_base(kb_id: int) -> None:
    """删除指定知识库的所有向量（级联删除）。"""
    _get_pymilvus_client().delete(
        collection_name=settings.milvus_collection_name,
        filter=f"kb_id == {kb_id}",
    )
    _clear_bm25_cache()
    logger.info("已删除 kb_id=%d 的所有向量", kb_id)
