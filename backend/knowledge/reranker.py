"""
重排（Rerank）—— 本地 CrossEncoder 精排。
===========================================================================
模型：BAAI/bge-reranker-base（默认本地目录加载，也可用 hub id）。
职责：
    1. 懒加载 CrossEncoder 单例（双检锁）
    2. 对候选片段按 (question, content) 打分并排序
    3. 模型不可用/推理失败时返回 None，由 retrieval 降级为 RRF 顺序

配置（core/config.py）：
    rerank_model_name  模型 id 或本地模型目录
    reranker_cache_dir 仅 hub id 模式的缓存目录（可为空）
===========================================================================
"""
import logging
import os
import threading
from typing import Any

from core.config import settings

logger = logging.getLogger(__name__)

_model = None
_model_failed = False
_model_lock = threading.Lock()
# 检索线程池并发调用重排时串行推理，避免 CPU 争抢与底层组件并发问题
_predict_lock = threading.Lock()


def _build(model_name: str, cache_dir: str | None, local_files_only: bool):
    """构造 CrossEncoder（单独抽出便于单测 mock，不在模块级导入重型依赖）。"""
    from sentence_transformers import CrossEncoder
    from torch.nn import Sigmoid

    return CrossEncoder(
        model_name,
        device="cpu",
        max_length=512,
        default_activation_function=Sigmoid(),
        cache_dir=cache_dir,
        local_files_only=local_files_only,
    )


def _allow_hub_network():
    """临时关闭 HF_HUB_OFFLINE，允许首次从 hub 下载模型；返回恢复所需状态。"""
    import huggingface_hub.constants as hf_constants

    old_offline = os.environ.get("HF_HUB_OFFLINE")
    old_const = hf_constants.HF_HUB_OFFLINE
    os.environ["HF_HUB_OFFLINE"] = "0"
    hf_constants.HF_HUB_OFFLINE = False
    return old_offline, old_const


def _restore_hub_network(state) -> None:
    """恢复 _allow_hub_network 修改的环境变量与常量。"""
    import huggingface_hub.constants as hf_constants

    old_offline, old_const = state
    if old_offline is None:
        os.environ.pop("HF_HUB_OFFLINE", None)
    else:
        os.environ["HF_HUB_OFFLINE"] = old_offline
    hf_constants.HF_HUB_OFFLINE = old_const


def _load_model():
    """加载 CrossEncoder 单例；失败时记录一次警告并返回 None。"""
    global _model, _model_failed
    if _model is not None or _model_failed:
        return _model

    with _model_lock:
        if _model is not None or _model_failed:
            return _model
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        model_name = settings.rerank_model_name
        cache_dir = settings.reranker_cache_dir or None
        try:
            if os.path.isdir(model_name):
                # 本地模型目录：直接加载，不访问网络
                _model = _build(model_name, cache_dir, local_files_only=True)
            else:
                # hub id：优先本地缓存，未命中时临时允许联网下载一次
                try:
                    _model = _build(model_name, cache_dir, local_files_only=True)
                except Exception:
                    state = _allow_hub_network()
                    try:
                        _model = _build(model_name, cache_dir, local_files_only=False)
                    finally:
                        _restore_hub_network(state)
        except Exception:
            logger.warning(
                "重排模型加载失败，检索将降级为 RRF 排序：%s",
                model_name,
                exc_info=True,
            )
            _model_failed = True
            return None
        logger.info("重排模型加载完成：%s", model_name)
        return _model


def rerank(
    question: str, candidates: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """
    用 CrossEncoder 对候选片段重排。

    Returns:
        按 rerank_score 降序的新列表（写入 rerank_score 并覆盖 score）；
        模型不可用/推理失败返回 None（调用方降级为 RRF 顺序）。
    """
    if not candidates:
        return []

    model = _load_model()
    if model is None:
        return None

    pairs = [(question, c["content"]) for c in candidates]
    try:
        with _predict_lock:
            scores = model.predict(pairs, batch_size=8, show_progress_bar=False)
    except Exception:
        logger.warning("重排推理失败，降级为 RRF 排序", exc_info=True)
        return None

    results: list[dict[str, Any]] = []
    for candidate, raw in zip(candidates, scores):
        score = float(raw)
        results.append({**candidate, "rerank_score": score, "score": score})
    results.sort(key=lambda item: item["rerank_score"], reverse=True)
    return results
