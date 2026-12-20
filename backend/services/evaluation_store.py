"""Durable evaluation records. Only metric fields are stored, never SSE bodies."""
from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Index, String, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from db.session import AsyncSessionLocal
from models.base import Base
from services.quality import Review, validate_review


class Record(Base):
    __tablename__ = "evaluation_records"
    __table_args__ = (Index("ix_evaluation_user_time", "user_id", "occurred_ms"),)

    user_id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), primary_key=True)
    record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    occurred_ms: Mapped[int] = mapped_column(BigInteger)
    metrics: Mapped[dict] = mapped_column(JSON)
    review: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


async def append(user_id: int, kind: str, record_id: str, when: datetime, metrics: dict):
    key = (user_id, kind, record_id)
    async with AsyncSessionLocal() as db:
        db.add(Record(user_id=user_id, kind=kind, record_id=record_id,
                      occurred_ms=int(when.timestamp() * 1000), metrics=metrics))
        try:
            await db.commit()
        except IntegrityError:
            # A replay must never overwrite an existing review.
            await db.rollback()
            if await db.get(Record, key) is None:
                raise


async def read_window(user_id: int, cutoff: datetime):
    query = (select(Record)
             .where(Record.user_id == user_id, Record.occurred_ms >= int(cutoff.timestamp() * 1000),
                    Record.occurred_ms <= int(datetime.now(timezone.utc).timestamp() * 1000))
             .order_by(Record.occurred_ms, Record.record_id))
    groups = {"run": [], "ttft": [], "event": []}
    async with AsyncSessionLocal() as db:
        rows = await db.stream_scalars(query.execution_options(yield_per=500))
        async for row in rows:
            payload = row.metrics
            if row.kind == "run":
                payload = dict(payload, generation_id=row.record_id, review=row.review,
                               ended_at=datetime.fromtimestamp(row.occurred_ms / 1000, timezone.utc))
            groups[row.kind].append(payload)
    return groups


async def save_review(user_id: int, generation_id: str, review: Review) -> bool:
    async with AsyncSessionLocal() as db:
        row = await db.get(Record, (user_id, "run", generation_id), with_for_update=True)
        if row is None:
            return False
        validate_review(row.metrics, review)
        row.review = review.model_dump()
        await db.commit()
        return True
