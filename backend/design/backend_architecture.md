# AI WorkSpace 后端架构设计（V0.4）

> 更新时间：2026-11-09
> 覆盖范围：整体分层、目录职责、三类会话链路、Agent Runtime、RAG、SSE 生命周期、数据模型与部署约束

![后端整体架构组织图](./backend_architecture.svg)

## 0. 一页看懂

```mermaid
flowchart TB
    subgraph L0["客户端"]
        FE["Vue 3 SPA<br/>普通对话 / Agent / 知识库问答"]
    end

    subgraph L1["接入层 · FastAPI Router"]
        AUTH_API["auth"]
        CHAT_API["conversation"]
        AGENT_API["agent"]
        KB_API["knowledge_base / document"]
        RAG_API["knowledge_chat"]
        FILE_API["file"]
        GEN_API["generation"]
    end

    subgraph L2["业务编排层 · services"]
        AUTH_SVC["auth_service"]
        LLM_SVC["llm_service<br/>超时 / 重试 / 熔断"]
        AGENT_SVC["agent_service<br/>SSE 编排 + 持久化"]
        RAG_SVC["rag_service<br/>固定 RAG 管线"]
        KB_SVC["knowledge_service<br/>知识库与文档统计"]
        DOC_SVC["document_service<br/>解析 / 索引 / 重试"]
        FILE_SVC["file_service"]
        GEN_MGR["generation_manager<br/>取消状态"]
    end

    subgraph L3["核心能力层"]
        subgraph AGENT_CORE["Agent Runtime"]
            RT["runtime.py<br/>ReAct Loop"]
            REG["registry.py<br/>工具注册"]
            EXE["executor.py<br/>统一执行 + 上下文注入"]
            TOOLS["tools/<br/>计算 / Excel / 图表<br/>知识库检索 / 联网搜索"]
        end

        subgraph RAG_CORE["RAG Kernel"]
            LOADER["loaders.py"]
            CHUNKER["chunker.py"]
            EMB["embedding.py"]
            VSTORE["vector_store.py"]
            RETRIEVE["retrieval.py"]
            RPROMPT["prompts.py"]
        end

        SSE["api/sse.py<br/>断连感知 SSE"]
        ASYNC["async_execution.py<br/>索引 / 检索线程池"]
        CIRCUIT["circuit_breaker.py"]
        SECURITY["security.py<br/>JWT / RSA"]
    end

    subgraph L4["数据与外部服务"]
        MYSQL[("MySQL")]
        MILVUS[("Milvus-lite")]
        DISK[("uploads/")]
        SECRET[("RSA 私钥文件")]
        LLM[("DeepSeek API")]
        WEB[("Tavily Search API")]
    end

    FE --> L1
    AUTH_API --> AUTH_SVC --> MYSQL
    CHAT_API --> LLM_SVC
    AGENT_API --> AGENT_SVC
    AGENT_SVC --> RT
    RT --> REG --> EXE --> TOOLS
    TOOLS -->|knowledge_search| RETRIEVE
    TOOLS -->|web_search| WEB
    RAG_API --> RAG_SVC
    RAG_SVC --> ASYNC --> RETRIEVE
    RAG_SVC --> RPROMPT
    RAG_SVC --> LLM_SVC
    KB_API --> KB_SVC --> MYSQL
    KB_API --> DOC_SVC
    DOC_SVC --> ASYNC
    ASYNC --> LOADER
    ASYNC --> CHUNKER
    ASYNC --> EMB
    ASYNC --> VSTORE
    FILE_API --> FILE_SVC --> DISK
    FILE_SVC --> MYSQL
    RETRIEVE --> VSTORE --> MILVUS
    LLM_SVC --> LLM
    LLM_SVC --> CIRCUIT
    AGENT_SVC --> MYSQL
    RAG_SVC --> MYSQL
    CHAT_API --> SSE
    AGENT_SVC --> SSE
    RAG_SVC --> SSE
    GEN_API --> GEN_MGR
    SECURITY --> SECRET

    classDef client fill:#eff6ff,stroke:#93c5fd,color:#1e3a8a
    classDef api fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    classDef service fill:#ecfdf5,stroke:#86efac,color:#166534
    classDef core fill:#fff7ed,stroke:#fdba74,color:#9a3412
    classDef data fill:#f5f3ff,stroke:#c4b5fd,color:#5b21b6
    class FE client
    class AUTH_API,CHAT_API,AGENT_API,KB_API,RAG_API,FILE_API,GEN_API api
    class AUTH_SVC,LLM_SVC,AGENT_SVC,RAG_SVC,KB_SVC,DOC_SVC,FILE_SVC,GEN_MGR service
    class RT,REG,EXE,TOOLS,LOADER,CHUNKER,EMB,VSTORE,RETRIEVE,RPROMPT,SSE,ASYNC,CIRCUIT,SECURITY core
    class MYSQL,MILVUS,DISK,SECRET,LLM,WEB data
```

### 阅读顺序

1. **先看分层**：Router 只做协议和权限校验，业务编排在 `services/`，算法与工具能力在 `agent/`、`knowledge/`。
2. **再看链路**：普通 Chat、Agent、知识库问答是三条独立入口，不要在概念上混成同一条链。
3. **最后看基础设施**：SSE、线程池、超时/熔断、缓存和密钥属于横切能力，被多条业务链路复用。

---

## 1. 分层职责

| 层 | 目录 | 核心职责 | 不应该做什么 |
|---|---|---|---|
| 接入层 | `api/` | 路由声明、鉴权依赖、请求参数校验、SSE 响应包装 | 不实现 Agent 循环、向量检索和复杂事务编排 |
| 业务编排层 | `services/` | 组织一次业务的完整流程、持久化、错误转换、事件顺序 | 不直接实现向量算法或工具业务细节 |
| Agent 核心 | `agent/` | ReAct 循环、工具注册/执行、工具 Schema 与结果协议 | 不关心 HTTP、SSE 序列化和数据库路由 |
| RAG 核心 | `knowledge/` | 文档解析、分块、Embedding、向量写入与检索 | 不负责会话、消息和 API 响应 |
| 契约层 | `schemas/` | Pydantic 请求/响应模型，统一 API 契约 | 不承载业务流程 |
| 数据访问层 | `db/`、`models/` | 异步 Session、ORM 模型、表关系 | 不在 ORM 模型里调用外部服务 |
| 横切基础层 | `core/` | 配置、JWT/RSA、线程池、熔断器 | 不包含具体会话业务 |

### 依赖方向

```text
api ──────► services ──────► agent / knowledge
 │              │                    │
 └──────► schemas                   └──────► db / external adapters

core ◄──── 所有层可依赖的基础能力（配置、安全、可靠性）
models ◄── db / services / api
```

约束原则：

- `knowledge/` 不反向依赖 `api/`。
- `agent/` 不直接操作 FastAPI 的 `Request`/`Response`。
- `api/` 不绕过 `services/` 直接拼接复杂 RAG 或 Agent 流程。
- 服务端会话身份（`user_id`、`kb_id`）只能由后端注入，LLM 参数不可覆盖。

---

## 2. 目录组织图

```text
backend/
├── main.py                         # FastAPI 入口、生命周期、路由注册、CORS
├── core/
│   ├── config.py                   # 环境配置：LLM、RAG、搜索、缓存、密钥
│   ├── security.py                 # JWT、RSA 私钥加载、密码哈希
│   ├── circuit_breaker.py          # LLM 熔断状态机
│   └── async_execution.py          # 索引/检索独立线程池与超时
├── db/
│   └── session.py                  # AsyncEngine / AsyncSessionLocal / get_db
├── models/                         # SQLAlchemy ORM
│   ├── user.py
│   ├── conversation.py
│   ├── message.py
│   ├── file.py
│   ├── knowledge_base.py
│   └── document.py
├── schemas/                        # Pydantic 契约
│   ├── auth.py
│   ├── conversation.py
│   ├── agent.py
│   ├── document.py
│   ├── generation.py
│   └── common.py
├── api/
│   ├── auth.py                     # 注册、登录、公钥
│   ├── conversation.py             # 会话 CRUD、普通 Chat SSE
│   ├── agent.py                    # Agent SSE 入口
│   ├── knowledge_base.py           # 知识库 CRUD
│   ├── document.py                 # 文档上传/删除/重试
│   ├── knowledge_chat.py           # 固定 RAG 问答 SSE
│   ├── generation.py               # 停止生成接口
│   ├── file.py                     # 通用文件上传
│   └── sse.py                      # 断连感知 StreamingResponse
├── services/
│   ├── auth_service.py
│   ├── llm_service.py              # DeepSeek 调用 + 超时/重试/熔断
│   ├── generation_manager.py       # 生成句柄/取消原因
│   ├── agent_service.py            # Agent 事件编排与消息落库
│   ├── rag_service.py              # 固定 RAG 管线
│   ├── knowledge_service.py
│   ├── document_service.py
│   └── file_service.py
├── agent/
│   ├── runtime.py                  # AgentContext + ReAct Loop
│   ├── executor.py                 # ToolResult 包装与上下文注入
│   ├── registry.py                 # 工具注册中心
│   ├── schema.py                   # ToolDefinition / ToolResult
│   ├── prompts.py                  # Agent System Prompt
│   ├── bootstrap.py                # 启动时注册工具
│   └── tools/
│       ├── calculator.py
│       ├── analyze_excel.py
│       ├── generate_chart.py
│       ├── knowledge_search.py
│       └── web_search.py           # Tavily + TTL/LRU 缓存
├── knowledge/
│   ├── loaders.py
│   ├── chunker.py
│   ├── embedding.py
│   ├── vector_store.py
│   ├── retrieval.py
│   └── prompts.py
└── design/
    ├── backend_architecture.md
    ├── backend_architecture.svg
    └── agent_architecture.svg
```

---

## 3. 三条核心业务链路

| 对比项 | 普通 Chat | Agent | 知识库问答 |
|---|---|---|---|
| 入口 | `POST /conversations/{id}/messages` | `POST /agent/{id}/messages` | `POST /knowledge-bases/{kb_id}/chat` |
| 编排者 | `api/conversation.py` | `agent_service` + `AgentRuntime` | `rag_service` |
| LLM 决策 | 直接生成文本 | Thought → Action → Observation 循环 | 固定顺序：先检索再生成 |
| 工具调用 | 不支持 | LLM 自主选择工具 | 不经过工具注册表 |
| 知识检索 | 无 | `knowledge_search` 按需调用 | 每轮必须检索 |
| 联网搜索 | 不支持 | `web_search` 按需调用 | 当前链路不启用 |
| 输出 | 文本 SSE | 文本 + 工具事件 SSE | 检索状态 + 来源 + 文本 SSE |

### 3.1 普通 Chat

```mermaid
sequenceDiagram
    participant FE as 前端
    participant API as conversation API
    participant LLM as llm_service
    participant DS as DeepSeek
    participant DB as MySQL

    FE->>API: POST /conversations/{id}/messages
    API->>DB: 校验会话 + 保存用户消息
    API->>LLM: chat_with_llm_stream(messages)
    LLM->>DS: 流式请求（超时/重试/熔断）
    loop 文本增量
        DS-->>LLM: delta
        LLM-->>API: text
        API-->>FE: SSE delta
    end
    API->>DB: 保存完整助手消息
    API-->>FE: done {message_id}
```

### 3.2 Agent

```mermaid
sequenceDiagram
    participant FE as 前端
    participant API as agent API
    participant SVC as agent_service
    participant RT as AgentRuntime
    participant EXE as execute_tool
    participant TOOL as Tool Handler
    participant LLM as DeepSeek

    FE->>API: POST /agent/{id}/messages
    API->>API: 校验 user/kb 归属、保存消息、构造 AgentContext
    API->>SVC: stream_agent_response()
    SVC->>RT: run(context, cancel_event)
    RT-->>FE: agent_start

    loop 最多 10 轮
        RT->>LLM: chat_with_tools_stream(messages, tools)
        LLM-->>RT: text 或 tool_call_delta
        RT-->>FE: text
        alt 存在 tool_calls
            RT-->>FE: tool_start {tool, arguments}
            RT->>EXE: execute_tool(name, args, context)
            EXE->>TOOL: handler(**merged_args)
            TOOL-->>EXE: data / exception
            EXE-->>RT: ToolResult(success/error)
            RT-->>FE: tool_result
            RT->>RT: 结果写入 Observation
        else 没有 tool_calls
            RT-->>SVC: 结束本轮
        end
    end

    SVC->>SVC: 持久化回答 + tool_results
    SVC-->>FE: done
```

### 3.3 知识库问答

```mermaid
sequenceDiagram
    participant FE as 前端
    participant API as knowledge_chat API
    participant RAG as rag_service
    participant POOL as 检索线程池
    participant RET as retrieval
    participant MILVUS as Milvus-lite
    participant LLM as DeepSeek

    FE->>API: POST /knowledge-bases/{kb_id}/chat
    API->>API: 校验知识库、解析/创建 knowledge 会话
    API-->>FE: start
    API-->>FE: retrieval_start
    API->>RAG: rag_chat_stream()
    RAG->>POOL: run_retrieval_sync(retrieve)
    POOL->>RET: question + user_id + kb_id
    RET->>MILVUS: Top-K + metadata filter
    MILVUS-->>RET: chunks + score
    RET-->>RAG: 阈值过滤后的片段
    RAG-->>FE: retrieval_result {sources}
    RAG->>LLM: system prompt + context + question
    LLM-->>RAG: 文本增量
    RAG-->>FE: text
    RAG->>RAG: 保存回答 + rag_sources
    RAG-->>FE: done {message_id, sources}
```

---

## 4. Agent Runtime

![Agent Runtime 详细架构图](./agent_architecture.svg)

### 4.1 ReAct 循环

```mermaid
flowchart LR
    START["agent_start"] --> CTX["组装 AgentContext<br/>system + history + user + file meta"]
    CTX --> THINK["Thought<br/>LLM + tool schemas"]
    THINK --> DECIDE{"有 tool_calls?"}
    DECIDE -- 否 --> FINAL["文本最终回答"]
    DECIDE -- 是 --> ACTION["Action<br/>execute_tool"]
    ACTION --> OBS["Observation<br/>ToolResult 写入上下文"]
    OBS --> LIMIT{"达到 10 轮?"}
    LIMIT -- 否 --> THINK
    LIMIT -- 是 --> ENDLIMIT["返回轮次上限提示"]
    FINAL --> PERSIST["agent_service 持久化"]
    ENDLIMIT --> PERSIST
```

### 4.2 当前工具

| 工具 | 作用 | 外部依赖 | 关键限制 |
|---|---|---|---|
| `calculator` | 安全数学计算 | 无 | AST 白名单，不执行任意代码 |
| `analyze_excel` | 读取用户 Excel 做统计分析 | 本地文件 | 强制校验文件归属 |
| `generate_chart` | 生成 ECharts 配置 | 无 | 原始配置只给前端，不直接塞给 LLM |
| `knowledge_search` | 在绑定知识库中检索片段 | Milvus-lite | `user_id/kb_id` 由服务端注入 |
| `web_search` | 联网搜索公开网页 | Tavily API | 固定搜索地址、超时重试、TTL/LRU 缓存、URL 安全过滤 |

### 4.3 工具协议

```text
ToolDefinition
  name + description + JSON Schema
            │
            ▼
ToolRegistry.register(definition, handler)
            │
            ▼
AgentRuntime 将 Schema 传给 LLM
            │
            ▼
LLM 返回 tool_calls
            │
            ▼
execute_tool(name, args, server_context)
  ├─ 校验工具存在
  ├─ 按 handler 签名注入 user_id/kb_id
  ├─ 执行 handler
  └─ 统一包装 ToolResult(success/error)
```

工具 handler 契约：

- 只返回业务数据 `dict`，不自行构造 `ToolResult`。
- 异常直接抛出，由 `executor` 转换为 `ToolResult.failure`。
- 不信任 LLM 参数中的身份字段，服务端注入值优先。
- 结果应有大小上限，避免挤占 LLM 上下文。

---

## 5. RAG 双层链路

RAG 分为“同步索引”和“在线检索”两条链路，二者都通过 `knowledge/` 适配层访问向量库。

### 5.1 文档索引

```mermaid
flowchart TD
    UPLOAD["上传文档<br/>POST /knowledge-bases/{id}/documents"] --> SAVE["保存文件 + File 记录"]
    SAVE --> DOC["创建 KnowledgeDocument<br/>PROCESSING"]
    DOC --> PQ["索引线程池<br/>run_index_sync"]
    PQ --> PARSE["loaders<br/>PDF / DOCX / TXT"]
    PARSE --> SPLIT["chunker<br/>分块 + overlap"]
    SPLIT --> EMBED["bge-small-zh-v1.5<br/>本地 Embedding"]
    EMBED --> WRITE["Milvus-lite<br/>写入向量 + metadata"]
    WRITE --> INDEXED["INDEXED<br/>更新 chunk_count"]
    PARSE -.异常.-> FAILED["FAILED<br/>服务端记录详细日志<br/>前端仅显示脱敏提示"]
    FAILED -.重试.-> RETRY["清理旧向量<br/>重新索引"]
    RETRY --> PQ
```

### 5.2 在线检索

```mermaid
flowchart LR
    A["知识库问答<br/>rag_service"] --> RET
    B["Agent<br/>knowledge_search"] --> RET
    RET["retrieval.retrieve()<br/>检索线程池"] --> VS["similarity_search<br/>user_id + kb_id filter"]
    VS --> SCORE["Top-K + 阈值过滤"]
    SCORE --> OUT["content / document_id<br/>chunk_index / page_number / score"]
```

### 5.3 向量与线程隔离

- Embedding 模型和 Milvus 客户端都使用双检锁初始化，避免并发首次加载重复创建。
- 文档解析、分块、向量写入、向量删除放在索引线程池。
- 在线检索放在独立检索线程池。
- 索引与检索线程池互不挤占，且分别配置并发数和超时。
- 同步线程无法被 `wait_for` 强制终止，超时后仍需通过并发上限控制资源。

---

## 6. SSE、取消与 LLM 可靠性

### 6.1 SSE 生命周期

```mermaid
stateDiagram-v2
    [*] --> Streaming: 创建 GenerationHandle
    Streaming --> Streaming: text / tool_start / tool_result
    Streaming --> Done: 正常生成完成
    Streaming --> Cancelled: 用户停止
    Streaming --> Error: LLM / 检索 / 持久化失败
    Streaming --> Disconnected: 客户端断连

    Done --> Cleanup: 移除活动生成
    Cancelled --> PersistPartial: 保存已生成内容
    Error --> PersistPartial: 有部分内容时保存
    Disconnected --> PersistPartial: aclose 触发清理
    PersistPartial --> Cleanup
```

统一行为：

1. 首帧 `start` 返回 `generation_id`，响应头也设置 `X-Generation-ID`。
2. 用户可调用 `POST /generations/{id}/cancel` 触发协作式取消。
3. 客户端断连时，`GenerationStreamingResponse` 标记 `client_disconnect` 并 `aclose()` 业务生成器。
4. 普通对话、Agent、RAG 都会在取消或断连时保存已生成的部分内容。
5. 所有路径最终移除 `GenerationHandle`，避免内存泄漏。

### 6.2 LLM 可靠性

```mermaid
flowchart TD
    REQ["LLM 调用"] --> OPEN{"熔断器是否打开?"}
    OPEN -- 是 --> FASTFAIL["快速失败<br/>友好提示"]
    OPEN -- 否 --> CALL["请求 / 流式调用"]
    CALL --> TIMEOUT{"超时?"}
    TIMEOUT -- 是 --> RETRYABLE["进入重试判断"]
    CALL --> STATUS{"连接失败 / 429 / 5xx?"}
    STATUS -- 是 --> RETRYABLE
    STATUS -- 否 --> SUCCESS["返回结果"]
    RETRYABLE --> HASEVENT{"流式已输出首帧?"}
    HASEVENT -- 是 --> FAIL["停止重试，保护不重复输出"]
    HASEVENT -- 否 --> ATTEMPTS{"还有重试次数?"}
    ATTEMPTS -- 是 --> BACKOFF["指数退避 + 抖动"] --> CALL
    ATTEMPTS -- 否 --> FAIL
    SUCCESS --> RESET["记录成功 / 关闭熔断"]
    FAIL --> TRIP["记录失败 / 达到阈值后打开熔断"]
```

关键规则：

- 非流式调用超时，默认 60 秒。
- 流式调用分别限制建立连接、片间空闲和总时长。
- 首帧后绝不重试，防止重复文本和重复工具调用。
- 熔断器为进程级共享状态，支持 `CLOSED → OPEN → HALF_OPEN → CLOSED`。
- 多 worker 时熔断状态不会共享，应迁移到 Redis 等外部存储。

---

## 7. 数据模型与持久化

```mermaid
erDiagram
    User ||--o{ Conversation : owns
    User ||--o{ File : uploads
    User ||--o{ KnowledgeBase : owns
    Conversation ||--o{ Message : contains
    Message o|--o{ File : attaches
    KnowledgeBase ||--o{ KnowledgeDocument : contains
    File ||--o| KnowledgeDocument : source
    KnowledgeBase o|--o| Conversation : binds

    User {
        int id PK
        string email
        string password_hash
    }
    Conversation {
        int id PK
        int user_id FK
        enum type "chat / agent / knowledge"
    }
    Message {
        int id PK
        int conversation_id FK
        enum role "user / assistant"
        text content
        json tool_results
    }
    File {
        int id PK
        int user_id FK
        int message_id FK
        string storage_path
    }
    KnowledgeBase {
        int id PK
        int user_id FK
        int conversation_id FK
        int doc_count
    }
    KnowledgeDocument {
        int id PK
        int knowledge_base_id FK
        int file_id FK
        enum status
        int chunk_count
    }
```

持久化说明：

- `message.tool_results` 保存 Agent 工具结果和 RAG 来源，刷新页面后可恢复卡片。
- `knowledge_base.doc_count` 只统计 `INDEXED` 文档，删除/失败后重新计算。
- `knowledge_base.chunk_count` 由文档表中 `INDEXED` 记录实时 SUM 聚合，不单独冗余。
- RSA 私钥不进入数据库或 Git，只从文件 / Docker secret 加载。
- `web_search` 缓存和生成任务句柄目前都在单进程内存中。

---

## 8. 启动、配置与部署

### 8.1 应用生命周期

```text
启动
 ├─ initialize_rsa_keys()
 ├─ create_tables()
 ├─ register_all_tools()
 ├─ init_collection() / Milvus-lite
 └─ 开始接收请求

关闭
 └─ shutdown_executors()
```

### 8.2 外部依赖

| 依赖 | 用途 | 当前形态 |
|---|---|---|
| MySQL | 用户、会话、消息、知识库元数据 | 独立 MySQL 8 |
| Milvus-lite | 向量检索 | 单文件 `milvus_data.db` |
| uploads/ | 用户文件和知识库原文件 | 本地卷/磁盘 |
| DeepSeek | Chat Completions / tools / 流式回答 | 远程 API |
| Tavily | Agent 联网搜索 | 远程 API |
| RSA 私钥 | 前端密码公钥加密后的后端解密 | 本地 PEM / Docker secret |

### 8.3 配置分组

| 分组 | 代表配置 |
|---|---|
| 数据库/认证 | `DATABASE_URL`、`JWT_SECRET_KEY`、`RSA_PRIVATE_KEY_PATH` |
| LLM | `DEEPSEEK_*`、`LLM_*` |
| RAG | `EMBEDDING_*`、`MILVUS_*`、`RAG_*` |
| 联网搜索 | `WEB_SEARCH_*` |
| 文件 | `UPLOAD_DIR`、`MAX_FILE_SIZE_MB` |

### 8.4 部署约束

- RSA 私钥已持久化，不再要求所有 worker 使用同一份内存密钥。
- 当前仍建议单进程运行：Milvus-lite 文件锁、线程池、生成任务注册表和熔断器均为进程内状态。
- 若切换多 worker，至少需要外置：
  - 向量存储：Milvus Server / 其他远程向量库；
  - 生成取消与状态：Redis；
  - LLM 熔断状态：Redis；
  - 搜索缓存：Redis；
  - 文件与向量数据：共享存储。
- SSE 反向代理必须关闭缓冲：
  - `proxy_buffering off`
  - `X-Accel-Buffering: no`

---

## 9. 扩展位置速查

| 要新增的能力 | 应该改哪里 |
|---|---|
| 新 Agent 工具 | `agent/tools/*.py` + `agent/bootstrap.py` |
| 新业务 API | `api/*.py` + `schemas/*.py` |
| 新业务编排 | `services/*.py` |
| 新外部模型/API | 独立 adapter/service，不要在 API 路由内直连 |
| 新向量检索策略 | `knowledge/retrieval.py`，保持问答和 Agent 共用 |
| 新持久化表 | `models/` + 迁移/建表逻辑 |
| 新可靠性策略 | `core/`，再由 service 调用 |

设计评审时优先回答三个问题：

1. 这段逻辑属于 Router、Service、Agent/RAG Core 还是 Adapter？
2. 它是否会阻塞 FastAPI 事件循环？
3. 失败、超时、取消和断连时，资源与用户内容是否都有明确归宿？
