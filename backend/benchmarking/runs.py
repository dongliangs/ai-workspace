"""Store per-account benchmark progress and reports using the existing database."""
import asyncio
import logging
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from sqlalchemy import JSON, DateTime, Index, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from benchmarking.datasets import AgentCase, Mode, SUITES, Suite
from benchmarking.runner import run_agent, run_rag
from benchmarking.scoring import summarize
from core.config import settings
from db.session import AsyncSessionLocal
from models.base import Base

logger = logging.getLogger(__name__)
_start_lock = asyncio.Lock()
_active_task: asyncio.Task | None = None
_CASE_TIMEOUT_SECONDS = 120


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"
    __table_args__ = (Index("ix_benchmark_user_started", "user_id", "started_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int]
    mode: Mapped[str] = mapped_column(String(8))
    version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model: Mapped[str] = mapped_column(String(128))
    configuration: Mapped[dict] = mapped_column(JSON)
    total: Mapped[int]
    summary: Mapped[dict] = mapped_column(JSON)
    cases: Mapped[list] = mapped_column(JSON)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _serialize(row: BenchmarkRun, *, detail: bool = False) -> dict:
    payload = {
        "id": row.id, "mode": row.mode, "version": row.version, "status": row.status,
        "started_at": row.started_at.replace(tzinfo=timezone.utc).isoformat(),
        "finished_at": row.finished_at.replace(tzinfo=timezone.utc).isoformat() if row.finished_at else None,
        "model": row.model, "configuration": row.configuration, "total": row.total, "summary": row.summary,
    }
    if detail:
        payload["cases"] = row.cases
    return payload


async def list_runs(user_id: int) -> list[dict]:
    async with AsyncSessionLocal() as db:
        rows = await db.scalars(
            select(BenchmarkRun).where(BenchmarkRun.user_id == user_id)
            .order_by(BenchmarkRun.started_at.desc(), BenchmarkRun.id.desc()).limit(20)
        )
        return [_serialize(row) for row in rows]


async def get_run(user_id: int, run_id: str) -> dict | None:
    async with AsyncSessionLocal() as db:
        row = await db.get(BenchmarkRun, run_id)
        return _serialize(row, detail=True) if row is not None and row.user_id == user_id else None


async def _save(run_id: str, mode: Mode, cases: list[dict], status: str) -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(BenchmarkRun).where(BenchmarkRun.id == run_id).values(
                cases=cases, summary=summarize(mode, cases), status=status,
                finished_at=None if status == "running" else _now(),
            )
        )
        await db.commit()


async def _run(run_id: str, suite: Suite) -> None:
    cases: list[dict] = []
    try:
        for case in suite.cases:
            start = perf_counter()
            try:
                async with asyncio.timeout(_CASE_TIMEOUT_SECONDS):
                    result = await run_agent(case) if isinstance(case, AgentCase) else await run_rag(case)
            except Exception as error:
                logger.warning("Benchmark %s case %s failed", run_id, case.id, exc_info=True)
                result = {
                    "status": "error", "metrics": {},
                    "error": "样本执行超时" if isinstance(error, TimeoutError) else "样本执行失败，请检查模型和检索服务",
                }
            cases.append({
                **result, "id": case.id, "category": case.category,
                "input": case.task if isinstance(case, AgentCase) else case.question,
                "duration_ms": round((perf_counter() - start) * 1000),
            })
            await _save(run_id, suite.mode, cases, "running")
        await _save(run_id, suite.mode, cases, "completed")
    except asyncio.CancelledError:
        await _save(run_id, suite.mode, cases, "interrupted")
        raise
    except Exception:
        logger.exception("Benchmark %s stopped", run_id)
        await _save(run_id, suite.mode, cases, "failed")


async def start_run(user_id: int, mode: Mode) -> dict | None:
    global _active_task
    suite = SUITES[mode]
    async with _start_lock:
        if _active_task is not None and not _active_task.done():
            return None
        configuration = {
            "embedding_model": settings.embedding_model_name,
            "top_k": settings.retrieval_top_k,
            "score_threshold": settings.retrieval_score_threshold,
            "fast_reply": settings.deepseek_fast_reply,
        }
        row = BenchmarkRun(
            id=uuid4().hex, user_id=user_id, mode=mode, version=suite.version,
            status="running", started_at=_now(), model=settings.deepseek_model,
            configuration=configuration, total=len(suite.cases), summary=summarize(mode, []), cases=[],
        )
        async with AsyncSessionLocal() as db:
            db.add(row)
            await db.commit()
        _active_task = asyncio.create_task(_run(row.id, suite))
        return _serialize(row, detail=True)


async def interrupt_unfinished_runs() -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(update(BenchmarkRun).where(BenchmarkRun.status == "running").values(
            status="interrupted", finished_at=_now(),
        ))
        await db.commit()


async def stop_active_run() -> None:
    if _active_task is None or _active_task.done():
        return
    _active_task.cancel()
    await asyncio.gather(_active_task, return_exceptions=True)
