from datetime import datetime

from pydantic import BaseModel


class GenerationCancelResponse(BaseModel):
    """停止生成接口返回的数据。"""

    generation_id: str
    conversation_id: int
    status: str = "cancelling"


class GenerationStatusResponse(BaseModel):
    """刷新页面后可查询的生成快照。"""

    generation_id: str
    conversation_id: int
    status: str
    content: str
    message_id: int | None = None
    event_count: int
    cancel_reason: str | None = None
    resumable: bool
    created_at: datetime
    updated_at: datetime
