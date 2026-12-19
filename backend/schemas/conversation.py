from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from typing import Generic, TypeVar

T = TypeVar("T")

from models.conversation import ConversationType
from models.message import MessageRole

class PageResponse(BaseModel, Generic[T]):
    ### 通用分页响应
    items: list[T]
    total: int
    page: int
    page_size: int

class ConversationCreate(BaseModel):
    # 会话标题（工作台输入框发送时通常把问题作为标题）
    title: str
    # 会话类型，默认 chat
    type: ConversationType = ConversationType.CHAT

class ConversationResponse(BaseModel):
    id: int
    user_id: int
    title: str
    type: str
    # Agent 会话持久化绑定的知识库 id（前端进入会话时恢复绑定状态）
    knowledge_base_id: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class MessageCreate(BaseModel):
    # 消息内容
    content: str
    # 携带的文件 id 列表（可选），三种会话类型都可携带
    file_ids: list[int] | None = None


class AutoMessageCreate(MessageCreate):
    """首条消息“创建会话 + 发送”一体化请求体（TTFT 优化）。

    不传 conversation_id 时，后端会在同一个请求内先创建 chat 会话再写入消息，
    省去前端“先 POST /conversations/create，再 POST 消息”的一次网络 RTT。
    """

    # 已有会话 id；为空表示新建会话
    conversation_id: int | None = None
    # 新会话标题；为空时后端截取 content 前 30 个字符
    title: str | None = None

class MessageFile(BaseModel):
    """消息关联的附件文件信息（前端历史消息附件展示用）"""

    id: int
    name: str
    size: int

class MessageResponse(BaseModel):
    id: int
    conversation_id: int
    role:MessageRole
    content: str
    created_at: datetime
    # 关联的附件文件列表（含文件名/大小，前端加载历史时展示附件 chip）
    files: list[MessageFile] = []
    # Agent 工具执行结果（刷新页面后恢复图表/数据）
    tool_results: list | None = None

    model_config = ConfigDict(from_attributes=True)