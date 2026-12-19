# schemas/agent.py
"""
Agent 消息请求 Schema。
===========================================================================
对应 POST /agent/{conversation_id}/messages 接口的请求体。
===========================================================================
"""
from pydantic import BaseModel


class AgentMessageCreate(BaseModel):
    """Agent 消息请求体。"""

    # 用户输入文本
    content: str
    # 携带的文件 id 列表（可选），供 Agent 工具调用
    file_ids: list[int] | None = None
    # 指定使用的工具列表（可选，不传则由 Agent 自行决定使用全部已注册工具）
    tools: list[str] | None = None
    # 绑定的知识库 id（可选）：绑定后 Agent 可调用 knowledge_search 检索该知识库，
    # 由服务端校验归属并注入，LLM 无法伪造
    kb_id: int | None = None


class AgentAutoMessageCreate(AgentMessageCreate):
    """Agent 首条消息“创建会话 + 发送”一体化请求体（TTFT 优化）。

    不传 conversation_id 时，后端在同一个请求内创建 agent 会话并写入消息，
    避免前端先建会话再发消息的额外 RTT。
    """

    # 已有会话 id；为空表示新建会话
    conversation_id: int | None = None
    # 新会话标题；为空时后端截取 content 前 30 个字符
    title: str | None = None
