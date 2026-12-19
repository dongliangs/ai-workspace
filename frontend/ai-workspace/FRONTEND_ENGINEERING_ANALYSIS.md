# AI WorkSpace 前端架构与工程化综合分析

> 审计对象：`ai-workspace` 当前工作树  
> 审计日期：2026-12-08  
> 当前分支：`v0.3-Rag`  
> 审计方式：静态代码阅读、依赖与配置检查、生产构建、类型检查、单元测试、ESLint、oxlint  
> 说明：本文已根据 2026-12-08 本轮修复重新核对。文中区分“当前已实现”“仍需验证”和“改进建议”，不以规划内容替代已实现能力。

---

## 1. 结论摘要

AI WorkSpace 前端已经形成一套可运行的 AI 对话工作台架构，并在本轮修复中补强了流式生命周期、质量门禁、首字性能和可观测性：

- Vue 3.5 + TypeScript + Vite 8 + Pinia 4 + Vue Router 5。
- 页面级路由懒加载，普通 Chat、Agent、知识库问答三种模式共享 `ChatWorkspace` 编排层。
- Pinia 管理认证、会话列表、知识库列表和当前会话状态。
- `axios` 承担普通 JSON、上传、下载；`fetch + ReadableStream` 承担 SSE/NDJSON 流式响应。
- 流式回复具备用户中止、总超时、空闲超时、HTTP/网络/流中断分类和页面内重试入口；活动请求绑定消息对象、会话 id 与 generation id，页面卸载和会话切换只断开当前消费者，不终止后台生成。
- 断线恢复已经落地：前端通过响应头或 start 事件绑定 generation id，在 `sessionStorage` 按 generationId 保存多条短期恢复记录；刷新页面或网络恢复后先查任务快照，运行中任务通过原始 SSE 事件回放续接，终态任务回退到持久化历史。
- 普通 Chat 与 Agent 的首条消息改为一体化接口，后端在同一次请求中创建会话并开始生成，省掉一次前端串行 RTT。
- 增量正文通过 `requestAnimationFrame` 按帧合并，Agent 处理步骤与工具事件，知识库问答处理检索、来源、正文和完成事件。
- SSE/NDJSON 已拆成独立协议解析状态机，支持 LF/CRLF、跨 chunk 拆包、多行 `data:`、`event`、`id`、注释、末尾残帧和 `[DONE]`。
- Markdown 已迁移到 `markdown-it`，保留代码复制、表格、标题和安全链接，同时禁用模型返回的原始 HTML。
- 已实现 TTFT、Network TTFT、Render TTFT 采样；后端提供进程内聚合接口，前端 `/observability` 看板展示 P50/P90/P95、成功率、分模式耗时和最近异常。
- 已建立轻量业务事件和全局异常上报：覆盖页面、认证、会话、消息、流式、工具、检索和上传；带 PII 字段过滤、错误去重和客户端限流。
- Element Plus 改为自动按需导入，`ChartRenderer` 改为异步组件，ECharts 不再进入普通聊天首屏关键路径。
- Chat 区域已经拆出消息、Markdown、Agent 步骤、工具卡、图表、来源列表、输入栏、上传器等可复用组件。
- 认证恢复为 localStorage 保存 access token、请求携带 Bearer；"记住我"只保存邮箱，不再保存密码或使用长期 HttpOnly Cookie。
- 构建、类型检查、oxlint、前端单测和后端测试均通过；ESLint 阻断项已清零，仍有 49 个非阻断格式 warning。

但工程化仍有明显短板：

| 维度 | 结论 | 状态 |
| --- | --- | --- |
| 架构分层 | 页面、组件、Composable、Store、API、Utils 边界基本清晰 | 已实现 |
| 状态管理 | Pinia 覆盖核心业务，局部状态与 Composable 并用 | 已实现 |
| SSE/流式 | 协议解析、增量读取、中止、超时、消费者/生产者解耦、generation 快照与事件回放已收口；恢复缓存仍是单进程内存实现 | 已实现 |
| 增量渲染 | 已用 `requestAnimationFrame` 合并一帧内文本更新；尚无 Markdown 增量缓存和虚拟列表 | 部分实现 |
| 首字响应度量 | 已采样并聚合 TTFT、Network TTFT、Render TTFT，提供 P50/P90/P95 和看板；仍是单进程内存数据 | 已实现 |
| 业务埋点 | 页面、认证、会话、消息、流式、工具、检索、上传事件已接入统一上报 | 已实现 |
| 异常监控 | Vue/JS/Router 全局异常与流式错误已上报、去重并进入看板 | 已实现 |
| 首屏优化 | 路由懒加载、Element Plus 按需导入、ECharts 异步加载已做；Element Plus 仍被入口预加载 | 部分实现 |
| 长列表性能 | 已有流式帧批处理；仍无虚拟列表和 Markdown 尾块缓存 | 部分实现 |
| 自动化质量门禁 | type-check、oxlint、前端单测、后端测试、构建通过；ESLint 为 0 error、49 warning | 部分实现 |

### 1.1 关键实测数据

本次生产构建共转换 `4141` 个模块，核心体积如下：

| 产物 | 原始体积 | gzip | 说明 |
| --- | ---: | ---: | --- |
| `element-plus` JS | 202.63 KB | 66.85 KB | 已按需导入，体积显著下降，但仍由入口预加载 |
| `element-plus` CSS | 98.82 KB | 13.07 KB | 已从完整库 CSS 缩小为实际使用组件样式，仍在入口加载 |
| `echarts` JS | 588.76 KB | 200.25 KB | 仍是大包，但已通过异步组件延迟到图表真正出现时加载 |
| `vendor` JS | 134.09 KB | 48.64 KB | axios、lucide 等三方依赖 |
| `vue-vendor` JS | 110.35 KB | 42.77 KB | Vue、Router、Pinia |
| `markdown` JS | 99.84 KB | 41.54 KB | `markdown-it` 及解析依赖，不进入入口预加载 |
| `ChatWorkspace` JS | 51.80 KB | 18.07 KB | Chat 共享编排与相关组件；含恢复入口、生命周期与事件逻辑 |
| 入口 `index` JS | 4.43 KB | 1.70 KB | 应用启动代码 |

`dist/index.html` 仍预加载 Vue、通用 `vendor`、Element Plus 和认证模块，但不预加载 `markdown` 与 `echarts`。这意味着 Markdown 和图表已经退出首屏关键路径；Element Plus 是下一阶段首屏体积的主要观察项，但由于已按需化，其风险显著低于修复前的全量注册。

### 1.2 质量基线

| 检查项 | 结果 | 说明 |
| --- | --- | --- |
| `pnpm build-only` | 通过 | 生产构建成功 |
| `pnpm exec vitest run` | 通过 | 6 个测试文件、48 个用例通过 |
| `pnpm type-check` | 通过 | `vue-tsc` 无错误 |
| `pnpm exec eslint . --quiet` | 通过 | 0 个 error，阻断项为零 |
| `pnpm exec oxlint src` | 通过 | 无告警 |
| `backend pytest` | 通过 | 114 个用例通过 |

---

## 2. 项目技术栈与目录结构

### 2.1 技术栈

| 分类 | 选型 | 当前用法 |
| --- | --- | --- |
| 框架 | Vue 3.5 | `<script setup>`、Composition API、SFC |
| 语言 | TypeScript 6 | 严格模式、`noUnusedLocals` 等开启 |
| 构建 | Vite 8 | Rolldown 分包、Oxc 压缩、CSS 代码分割 |
| 状态 | Pinia 4 | Setup Store |
| 路由 | Vue Router 5 | History 模式、懒加载、鉴权守卫 |
| UI | Element Plus 2 | 通过 `unplugin-auto-import` + `unplugin-vue-components` 按需导入组件、函数与样式 |
| 图标 | lucide-vue-next | 各组件显式按需导入 |
| 样式 | Tailwind CSS 4 + CSS Variables | 原子类与 `--aws-*` 设计 token 并存 |
| HTTP | axios | JSON、上传、下载 |
| 流式 | Fetch + ReadableStream | SSE/NDJSON |
| 图表 | ECharts 6 | Core 按需注册 bar/line/pie |
| Markdown | markdown-it 15 | 标准 Markdown、受控 HTML、代码块拆分和测试 |
| 测试 | Vitest 4 + Vue Test Utils | jsdom |

### 2.2 核心目录

| 目录 | 职责 |
| --- | --- |
| `src/main.ts` | 创建应用，挂载 Pinia、Router；Element Plus 由 Vite 插件按需注入 |
| `src/router/index.ts` | 路由表、页面懒加载、登录守卫 |
| `src/layouts` | 已登录布局、认证布局 |
| `src/views` | 页面级视图 |
| `src/components/chat` | 对话 UI 与渲染组件 |
| `src/components/layout` | 侧边栏、顶栏 |
| `src/components/common` | 通用上传组件 |
| `src/composables/chat` | 对话消息、流式回复、模式配置 |
| `src/stores` | 认证、会话、知识库状态 |
| `src/api` | 接口定义与 DTO 类型 |
| `src/utils` | 请求、RSA、Markdown、TTFT 等基础能力 |
| `src/assets` | 全局样式与设计 token |

---

## 3. 架构设计

### 3.1 分层结构

```text
页面层 Views
  ├─ Home / Auth / Workspace
  ├─ ChatView / AgentView / KnowledgeView
  └─ KnowledgeBaseList / KnowledgeBaseDetail / Workflow
          │
编排层 ChatWorkspace
  ├─ ChatHeader / ChatWelcome / MessageList
  ├─ ChatInputBar / FileUploader
  └─ Agent、知识库、工具与图表渲染
          │
逻辑复用层 Composables
  ├─ useChatMessages
  ├─ useStreamReply
  └─ useChatMode
          │
状态层 Pinia
  ├─ auth
  ├─ chat
  └─ knowledgeBase
          │
接口层 API
  ├─ auth / conversation / file
  └─ knowledgeBase / knowledgeChat
          │
基础设施 Utils
  ├─ request: axios + fetch stream
  └─ rsa: Web Crypto
```

这套结构的主要优点是：

- 页面只负责路由上下文和模式差异，三种对话模式复用一个编排组件。
- 请求、鉴权、流式解析集中在基础设施层，避免组件重复处理协议。
- 会话列表由 Pinia 共享，侧边栏与工作台可以复用。
- 对话消息状态留在页面 Composable，避免把长文本和高频流式状态塞进全局 Store。

主要边界问题是：

- `ChatWorkspace.vue` 同时承担布局、首条消息发送、上传、流式编排、Agent 工具选择、知识库绑定、滚动和交互弹层，职责仍偏重。
- 知识库列表页和详情页分别约 `801`、`1378` 行，页面内包含大量弹窗、上传、轮询、表格和样式逻辑，后续维护成本较高。
- Composable 与组件之间既有清晰复用，也存在类型和工具函数重复定义。

### 3.2 应用启动链路

```text
index.html
  → src/main.ts
  → 引入 main.css
  → createApp(App)
  → app.use(createPinia())
  → app.use(router)
  → App.vue <RouterView />
  → 路由懒加载对应布局和页面
```

Element Plus 不再在入口调用 `app.use(ElementPlus)`，完整 `dist/index.css` 也不再由 `main.ts` 引入。模板组件和 `ElMessage` / `ElMessageBox` 由编译期插件按实际使用位置注入，因此入口启动链路更短，但登录页、布局和入口依赖实际使用到的组件仍会形成公共 Element Plus chunk。

### 3.3 路由架构

| 路径 | 页面 | 布局 | 说明 |
| --- | --- | --- | --- |
| `/` | Home | 无 | 未登录落地页 |
| `/auth` | Auth | AuthLayout | 登录/注册 |
| `/workspace` | Workspace | AppLayout | 登录后工作台 |
| `/chat` | ChatView | AppLayout | 普通聊天 |
| `/agent` | AgentView | AppLayout | Agent 聊天 |
| `/knowledge` | KnowledgeBaseList | AppLayout | 知识库列表 |
| `/knowledge/chat` | KnowledgeView | AppLayout | 知识库问答 |
| `/knowledge/:id` | KnowledgeBaseDetail | AppLayout | 知识库详情 |
| `/workflow` | Workflow | AppLayout | 当前为占位页 |

路由设计特点：

- 所有页面均使用动态 `import()` 懒加载。
- `/chat`、`/agent`、`/knowledge/chat` 通过 `meta.flush` 取消外层 stage 内边距。
- `/knowledge/chat` 必须放在 `/knowledge/:id` 前，避免动态段误匹配。
- `beforeEach` 对 `/workspace`、`/chat`、`/agent`、`/knowledge` 前缀做登录保护。
- 未登录跳登录页并携带 `redirect`；已登录访问 `/auth` 或 `/` 时跳工作台。
- 路由守卫以“token 非空”作为登录判断，不校验 token 是否过期。

### 3.4 布局架构

`AppLayout` 使用固定侧栏、顶部栏和可滚动内容区：

```text
┌─────────────┬───────────────────────────┐
│ AppSidebar  │ AppHeader                 │
│ 220px       ├───────────────────────────┤
│             │ app-stage                 │
│ 对话记录     │   RouterView              │
│ 用户信息     │   flush 页面无 padding     │
└─────────────┴───────────────────────────┘
```

`AppSidebar` 在 `/chat` 和 `/agent` 下展示对应类型的会话记录。会话列表使用 Element Plus `v-infinite-scroll` 触底分页。

`AppLayout` 挂载后调用 `authCurrentUser()` 拉取最新用户信息。该请求失败时只执行 `console.error`，不影响页面进入。

---

## 4. 状态管理

### 4.1 Pinia Store 总览

| Store | 主要状态 | 主要方法 | 持久化 |
| --- | --- | --- | --- |
| `auth` | `token`、`user`、`loading`、`error` | `login`、`register`、`logout`、`authCurrentUser`、`rememberedCredentials` | access token 与用户摘要写入 localStorage；记住我只存邮箱 |
| `chat` | `sessions`、`currentId`、`listType`、分页、`loading`、`justCreated`、`pendingPrompt` | `createSession`、`adoptSession`、`fetchRecent`、`loadMore`、`selectSession` | 无 |
| `knowledgeBase` | 列表、当前知识库、文档、加载状态、轮询定时器 | 列表 CRUD、详情加载、上传、删除、重试、轮询 | 无 |

### 4.2 `auth` Store

认证状态的关键实现：

- `aws_auth_state` 保存 token 字符串。
- `auth_user` 保存用户信息 JSON。
- `aws_auth_remember` 只保存 `{ email }`；“记住我”不再保存密码。
- token 非空即视为已登录。
- 请求拦截器和流式请求都会自动注入 `Authorization: Bearer <token>`。
- 401 会清空登录态并跳转登录页。
- 登录和注册前通过 `/auth/public-key` 获取 RSA 公钥，缓存公钥 Promise，使用 Web Crypto 加密密码。
- 当前没有 Refresh Token、HttpOnly 持久会话 Cookie 或服务端会话续期逻辑；长期登录能力仍由本地 access token 决定。

当前风险：

- 明文密码持久化问题已修复，旧数据读取时会迁移为只保留邮箱。
- token 仍位于 localStorage，存在 XSS 后可读取的风险。若后续重新评估 HttpOnly Cookie，必须同步设计 CSRF、跨域、SSE 鉴权和 401 续期，不能只替换登录接口。
- 注册成功后只持久化 token，不写内存 token/user，然后切回登录页，行为依赖 UI 流程。
- `authCurrentUser` 失败只有 `console.error`，没有结构化上报、错误指纹或告警，线上无法可靠追踪。

### 4.3 `chat` Store

会话 Store 管理：

- 会话列表按 `chat` / `agent` 类型过滤。
- 第一页 `page_size=20`，触底累加。
- `currentId` 表示当前会话，`null` 表示新对话欢迎态。
- `pendingPrompt` 用于工作台输入后跨路由把首条提示词交给 Chat 页面。
- 普通 Chat / Agent 首条消息不再先请求 `/conversations/create`：请求直接进入 `/conversations/messages` 或 `/agent/messages`，后端在首帧回传新会话 id。
- `adoptSession` 接管后端一体化接口创建的会话，补入侧栏并设为当前会话。
- `justCreated` 用于避免新会话回填后立即加载历史覆盖当前消息；它仍是跨 Store、路由和页面生命周期的隐式标记。

设计上的优点：

- 侧边栏和工作台共享同一份最近会话。
- 会话列表分页和类型过滤集中在 Store。
- 页面负责消息状态，避免全局 Store 持有高频变化的流式消息。

设计上的风险：

- 首条消息的会话 id 要等首帧 `start` / `agent_start` 才可知，侧栏接管与消息状态仍存在跨层时序依赖。
- 流式生成期间切换会话没有统一锁。页面监听 `currentId` 后会清空消息，而正在进行的流仍可能继续写旧索引，存在空对象访问和消息错位风险。
- 会话列表与 Chat/Agent 路由的切换之间存在多个重复拉取入口。

### 4.4 `knowledgeBase` Store

知识库 Store 同时承担：

- 知识库列表与 CRUD。
- 知识库详情接口和文档列表。
- 文档上传进度。
- 索引失败重试。
- `pending/processing` 文档的 5 秒轮询。

轮询设计：

- 仅当文档状态为 `pending` 或 `processing` 时启动。
- 每轮刷新知识库与文档列表，更新统计。
- 全部到达终态后自动停止。
- 页面卸载时调用 `stopPolling()`。

当前风险：

- `setInterval` 不等待上一轮请求结束。如果单次请求超过 5 秒，下一轮仍会触发，可能造成请求重叠。
- `stopPolling()` 只清除定时器，已经发出的请求仍可能继续完成。
- `fetchAll` 和 `rename` 中残留 `console.log`。
- 列表创建/重命名后，Store 已本地更新，页面又调用一次 `fetchAll`，存在重复请求和状态刷新成本。

### 4.5 页面局部状态与 Composable

对话页面把高频状态放在 `useChatMessages`：

- `messages`
- `input`
- `attachments`
- `hasUploading`
- `historyLoading`
- `loadSeq`
- `uid`
- 时间与文件大小格式化

历史加载使用 `loadSeq` 丢弃过期响应：

- 快速切换会话时，只有最后一次请求允许写入。
- 如果发现已有 pending 或 user 消息，会放弃本次历史覆盖。

这是项目中处理竞态较好的一个实现。

### 4.6 状态管理建议

| 优先级 | 建议 | 目标 |
| --- | --- | --- |
| P0 | 流式请求与 `conversationId` 绑定，切换会话前中止或确认 | 消除旧流写入新状态 |
| P0 | 在 `ChatWorkspace` 卸载和会话切换时调用停止能力 | 防止组件销毁后流继续写消息 |
| P1 | 把 `justCreated` 改成显式会话初始化上下文 | 降低隐式时序耦合 |
| P1 | 为知识库轮询增加 in-flight 判断和 `AbortController` | 防止请求重叠 |
| P1 | 把消息列表按 `conversationId` 建模，或明确每次切换销毁流任务 | 支持后台流和会话恢复 |
| P2 | 统一列表刷新策略，避免 Store 更新后立即全量重拉 | 减少冗余请求 |

---

## 5. 请求层与接口封装

核心文件：[src/utils/request.ts](src/utils/request.ts)

### 5.1 普通请求

统一创建 axios 实例：

- `baseURL = VITE_APP_API_BASE_URL + VITE_GLOB_API_URL`
- 默认超时 15 秒
- 默认 `Content-Type: application/json;charset=utf-8`
- 请求拦截器注入 Bearer token
- FormData 请求主动删除默认 JSON Content-Type，让浏览器生成 boundary

对外方法：

| 方法 | 用途 |
| --- | --- |
| `request` | 核心泛型请求 |
| `get` | Query 查询 |
| `post` | 创建或提交 |
| `put` | 整体更新 |
| `patch` | 局部更新 |
| `del` | 删除 |
| `download` | Blob 下载、文件名解析、自动保存 |
| `upload` | FormData、进度回调、默认 60 秒超时 |
| `stream` | Fetch 流式读取、超时、中止和 TTFT 时点回调 |

### 5.2 响应协议

普通接口统一按以下信封处理：

```ts
interface ApiResult<T> {
  code: number
  data: T
  message: string
}
```

- `code === 0`：剥离信封，业务层直接拿 `data`。
- 业务码 401：登出并跳登录页。
- 其他业务码：`ElMessage.error` 后 reject。
- HTTP 401/403/404/500、超时、断网都有统一提示。
- Blob/ArrayBuffer 绕过信封拆包。
- 下载接口若错误地返回 JSON Blob，会尝试解析并展示错误。

### 5.3 上传与下载

上传能力包括：

- 单文件和多文件。
- `FormData` 额外字段。
- 上传百分比回调。
- 可覆盖超时时间。

下载能力包括：

- GET/POST。
- `Content-Disposition` 文件名解析。
- Blob URL 创建和释放。
- 临时 `<a>` 触发浏览器下载。

### 5.4 RSA 密码加密

核心文件：[src/utils/rsa.ts](src/utils/rsa.ts)

- 运行时从后端获取 SPKI PEM 公钥。
- PEM 转 ArrayBuffer。
- 使用 `crypto.subtle.importKey` 导入 RSA-OAEP 公钥。
- 密码加密后 Base64 发送。
- 公钥导入结果缓存，避免重复 import。

该机制减少密码在网络请求体中的明文暴露，但不能替代 HTTPS。

### 5.5 请求层问题

- 普通请求、流式请求各自拼完整 URL，环境变量变更时需要注意两套实现保持一致。
- 全局 toast 与页面局部错误条并存，部分接口会同时出现两种提示。
- 普通请求尚未建立统一 request ID、慢请求阈值和接口级 trace 透传。
- 流式请求不走 axios 拦截器，当前由 `StreamError`、`finishStream` 和 TTFT tracker 独立收口。
- TTFT 与流式业务事件共享前端 `trace_id`，但尚未传到每个普通 API 和后端 generation 任务，不能视为完整分布式链路追踪。
- telemetry 写接口使用 `sendBeacon`/`keepalive fetch`，因此没有 Bearer 鉴权；目前依赖客户端限流、Pydantic schema 和内存环形缓冲控制风险，生产环境仍应增加网关限流与来源校验。

---

## 6. 长连接、SSE 与流式响应

### 6.1 当前传输方案

项目中未发现 WebSocket 或原生 EventSource。所有大模型增量输出均采用：

```text
POST + fetch + ReadableStream
```

选择该方案的原因合理：

- 大模型聊天是客户端请求后服务端单向持续推送，SSE 语义更匹配。
- 原生 `EventSource` 只支持 GET，不能直接携带 JSON body 和自定义 Authorization Header。
- 使用 `fetch` 可以 POST 消息体、携带 Bearer token、使用 `AbortController`。
- `ReadableStream` 可以边接收边解析，不必等待完整响应。

### 6.2 流式请求链路

```text
用户点击发送
  → 创建 assistant 占位消息
  → 创建 ActiveStreamRequest（request id + AbortController + message 引用 + conversationId + generationId + eventOffset）
  → 普通 Chat / Agent 首条消息直接 POST 一体化 messages 接口
  → fetch(url, { signal, Authorization })
  → 从 X-Generation-ID 响应头或 start 事件绑定 generation id
  → 写入 sessionStorage 恢复记录
  → 检查 response.ok
  → response.body.getReader()
  → TextDecoder(stream: true)
  → 独立 SSE/NDJSON 解析状态机
  → StreamFrame
  → async generator yield 一条 payload
  → API 层 JSON.parse
  → 映射成 Chat/Agent/Knowledge 事件
  → 正文增量进入 rAF 缓冲，下一帧统一更新消息响应式对象
  → 完成、用户停止、页面接管或异常统一执行 finishStream
  → 消息 pending=false + 工具/步骤收尾
  → TTFT tracker 与业务 trace 一次上报
```

如果页面刷新或网络中断：

```text
loadPendingGeneration(mode)
  → GET /api/generations/{generation_id}
  → status=running：
      POST /api/generations/{generation_id}/resume?offset=N
      → 回放缓存 SSE 事件并继续订阅
  → status=completed/cancelled/error：
      清理恢复记录
      → 加载会话持久化历史
  → 404：
      任务已过期或不属于当前用户，清理记录
```

### 6.3 分帧与解析

`stream()` 会根据显式参数或响应 `content-type` 判断格式：

- 包含 `ndjson`：NDJSON。
- 其他情况：默认 SSE。

SSE 解析规则：

- 解析器实现在 `src/utils/streamParser.ts`，按行消费而不是要求一次 chunk 正好以 `\n\n` 结束。
- 同时支持 LF、CRLF 和跨 chunk 的半个 CRLF。
- 同一事件内收集所有 `data:` 行，并用换行拼接。
- 解析 `event:`、`id:`，忽略 `:` 开头的注释/心跳行。
- `data: [DONE]` 由请求层识别并终止生成器。
- 连接正常结束时提交解析器尾部残帧，避免最后一条无空行事件丢失。

NDJSON 解析规则：

- 使用换行符切分。
- 每行 trim 后 `yield`。
- 流结束后处理末尾无换行的残余数据。

### 6.4 三种业务流

| 模式 | API | 事件/数据 |
| --- | --- | --- |
| 普通 Chat | `sendMessageStream` | `content`、`delta.content`、`choices[0].delta.content`，非 JSON 时按纯文本兜底 |
| Agent | `sendAgentMessageStream` | `agent_start`、`text`、`tool_start`、`tool_result`、`done` |
| 知识库 | `sendKnowledgeMessageStream` | `start`、`retrieval_start`、`retrieval_result`、`text`、`done`、`error` |

### 6.5 中断与超时

当前实现严格区分三类生命周期：

- 用户手动停止：先标记“待确认取消”并调用 `POST /generations/{id}/cancel`，再 abort 本地消费者；取消成功或确认任务不存在后才清理恢复记录。
- 页面卸载/会话切换：只 abort 当前本地消费者，后台生成继续，保留 generation 恢复记录。
- 内部超时/网络中断：保留恢复记录，后续联网或刷新时查询与回放。

取消接口失败时，前端保留 generationId 和 `cancelRequestedAt`，网络恢复后优先重试取消，不会把任务当成普通断线继续恢复回答；该状态也不会显示普通“重新生成”入口，避免产生重复后台任务。

超时策略：

- 总超时默认 `0`，不限制整次大模型生成时长。
- 空闲超时默认 `60s`。
- 每读取到一个数据块都会重置空闲超时。
- 总超时和外部用户中断通过 `mergeSignals` 合并。

异常分类：

| 错误码 | 场景 | UI |
| --- | --- | --- |
| `network` | Fetch 建连失败、DNS、服务不可达 | 网络连接失败 |
| `http` | 非 2xx | 使用服务端 message 或状态码提示 |
| `stream` | 已建连后读取中断 | 保留已收到内容并提示未完成 |
| `timeout` | 总超时或空闲超时 | 按是否已收到内容区分文案 |
| `AbortError` + stopIntent=user | 用户主动停止 | 静默，视为正常停止 |
| `AbortError` + stopIntent=dispose | 页面卸载/会话切换 | 上报 `stream_detach`，保留恢复记录 |

`StreamError.received` 用于区分“尚未收到内容”和“收到部分内容后中断”。

### 6.6 资源释放

流结束或抛出异常时执行：

- 清理外部 signal 与内部超时 signal 的监听器。
- `reader.cancel()`。
- `reader.releaseLock()`。
- 清理总超时与空闲超时。

这能及时通知浏览器停止读取，但服务端不再把 HTTP 消费者断开等同于业务取消。后端使用生产者/消费者分离：HTTP 响应只订阅生成事件，断开时解除订阅；后台 pump 继续消费 LLM 流并把原始 SSE 帧写入事件缓存。

`ChatWorkspace` 在页面卸载、普通会话切换、知识库会话切换时调用 `dispose()`；`dispose()` 只 abort 当前活动请求，并递增 recovery epoch，防止未完成的恢复查询在组件卸载后重新发起流。每帧写入前都会校验 request id 和 abort signal，因此旧请求即使晚到回调也不能写入新会话消息数组。相同会话内 `activeRequest` 未清空前，第二次 `runReply()` 会直接返回，避免同一输入控件产生并发生成。

### 6.7 当前 SSE 实现限制

| 限制 | 影响 | 建议 |
| --- | --- | --- |
| 已解析 `event:` / `id:`，但业务仍主要依赖 JSON `type` | 两套事件类型同时存在，协议约束需要后端保持一致 | 固定 JSON `type` 为主协议，`event` 作为兼容字段 |
| 自动恢复依赖前端触发 | 浏览器不产生 `online` 事件且用户不刷新时，界面不会主动轮询 | 可增加退避轮询或 Service Worker 保活 |
| 恢复记录最多保留 20 条、30 分钟 | 长时间离线或大量并行任务可能淘汰较早记录 | 按 generationId 多记录已落地；后续可提升容量并迁移到服务端任务列表 |
| generation 快照在单进程内存 | 进程重启、多 worker 路由不一致时会丢失任务 | Redis Pub/Sub + 持久化 generation 表 |
| 终态/事件仅保留 30 分钟、最多 200 条 | 极长任务或高并发下旧任务会被淘汰 | 按租户配额持久化事件与正文快照 |
| 只支持 POST 流式封装 | 其他 GET SSE 场景需要额外适配 | 抽象 request init，而非只支持 JSON body |
| 续传事件按进程内序号回放 | 多实例切换后序号无法跨节点延续 | 事件写入 Redis Stream，使用可跨实例的 cursor |

### 6.8 与 WebSocket 的选择

当前场景继续使用 SSE/Fetch Stream 是合理的：

- 聊天 token 是单向下行。
- 请求天然需要 context、内容、文件 ID、知识库 ID。
- HTTP 鉴权、错误码、代理和可观测性更容易统一。

只有在以下需求出现时再考虑 WebSocket：

- 双向实时协作。
- 服务端主动推送多类全局事件。
- 同一连接承载多个会话的并发任务。
- 强交互的低延迟控制通道。

### 6.9 知识库索引状态轮询

知识库索引状态未使用 SSE/WebSocket，而是 5 秒轮询：

```text
GET /knowledge-bases/:id
GET /knowledge-bases/:id/documents
```

这是对分钟级异步索引任务的简化实现，适合当前规模。若后续文档量、并发上传量或实时性要求提升，可将索引状态改为 SSE 推送，减少轮询和重复详情请求。

---

## 7. 大模型增量数据渲染

### 7.1 普通 Chat

```text
sendMessageStream(null | conversationId)
  → for await (chunk)
  → tracker.markFirstEvent / markFirstText
  → batcher.append(chunk.content)
  → requestAnimationFrame
  → messages[idx].content += 本帧合并文本
  → scrollToBottom()
```

新建会话时请求直接进入 `/conversations/messages`，不再先等待 `/conversations/create`。首帧 `start` 事件会回传 `conversation_id` 和模型名，前端通过 `adoptSession` 补入侧栏。

收到第一段非空内容后，`AssistantMessage` 从打字点切换到 `MarkdownContent`。正文增量由 `requestAnimationFrame` 合并，避免同一帧内多个 token 分别触发响应式更新和 Markdown 重解析。

### 7.2 Agent

`runAgentReply` 处理多类事件：

- `agent_start`：添加“思考任务”步骤。
- `text`：进入 rAF 文本缓冲，按帧追加正文。
- `tool_start`：更新上一个运行步骤，新增工具步骤和工具卡。
- `tool_result`：按工具名匹配最后一个运行中的工具卡并更新状态/结果。
- `done`：结束 pending，写入后端 message id。

异常或用户停止时，`finalizeAgentMessage` 会把仍在运行的工具和步骤收尾，避免永久转圈。
工具事件本身仍立即更新状态，只把滚动预约到下一帧，以兼顾状态及时性和布局成本。

### 7.3 知识库问答

`runKnowledgeReply` 使用检索状态机：

- `start`：开始。
- `retrieval_start`：显示“正在检索知识库...”。
- `retrieval_result`：保存来源，结束检索态。
- 第一个 `text`：结束检索态，开始正文增量渲染。
- `done`：结束 pending，保存 message id、conversation id 和来源兜底。
- `error`：保留已有内容，展示错误条。

来源组件 `SourceReferenceList` 展示文件名、页码、片段序号和可选原文。

### 7.4 Markdown 渲染

项目已使用 `markdown-it 15` 替换自定义解析器。组件入口是 [src/components/chat/MarkdownContent.vue](src/components/chat/MarkdownContent.vue)，解析与渲染规则集中在 [src/utils/markdown.ts](src/utils/markdown.ts)。

支持：

- 代码围栏和语言标签。
- 标题。
- 加粗、斜体、行内代码。
- 无序列表、有序列表。
- 引用。
- 表格。
- 代码块复制。
- 最后段落强调。
- 原有“编号 + 加粗标题”的模型输出排版兼容。

安全处理：

- `markdown-it` 配置 `html: false`，模型返回的原始 HTML 会被转义。
- 链接统一补充 `target="_blank"` 和 `rel="noopener noreferrer"`。
- `javascript:` 等危险链接由 `markdown-it` 的默认校验规则拒绝。
- 代码块从 token 流中拆为独立 Vue 片段，代码正文通过插值渲染，复制按钮继续可用。
- 表格通过 renderer 规则保留现有 `.md-table-wrap` / `.md-table` 样式契约。

文本片段仍通过 `v-html` 插入由 `markdown-it` 生成的受控 HTML，因此后续若开启插件、增加 HTML 白名单或自定义 renderer，必须同步补充 XSS 测试。

### 7.5 增量渲染成本

已完成的调度优化：

- 同一帧内多个 `text` chunk 合并成一次 `content +=`。
- 文本更新和滚动共用一次 rAF，避免每个 token 都触发 Vue patch。
- 流结束、异常、用户停止时调用 `flush()`，不会丢失最后一批缓冲。
- Agent 的工具事件只预约下一帧滚动，不重复修改滚动容器。

仍存在的渲染成本：

- 每个 rAF 提交后，`MarkdownContent.segments` 仍会从头解析完整正文。
- 解析结果仍通过 `v-html` 替换文本片段 HTML，长回答后段的解析和 DOM patch 成本会累积。
- 滚动仍是无条件滚到底部；用户主动向上阅读时可能被拉回。
- 消息列表没有虚拟化，已结束消息和流式消息都会留在 DOM 中。

因此当前问题已经从“每个 token 都更新”收敛为“每帧仍全量解析 Markdown”。它不是流式网络问题，而是长文本解析、DOM patch 与长列表布局问题。

### 7.6 当前增量渲染优点

- 不等完整响应，不做假打字动画，真实首字到达即可出现。
- 占位消息先入列表，用户即时获得请求已发出的反馈。
- 普通 Chat、Agent、知识库三套流协议在 Composable 内统一收尾。
- 首条消息不再串行等待创建会话，减少一次前端可见 RTT。
- 一帧内多个 token 合并提交，兼顾真实流式感和主线程压力。
- 错误时保留已生成部分，不会整段丢失。
- 停止、重试、复制等操作已具备。

### 7.7 渲染优化建议

| 优先级 | 建议 | 预期 |
| --- | --- | --- |
| P0 | 自动滚动只在用户仍位于底部时触发 | 避免用户向上阅读时被强制拉回 |
| P0 | 页面卸载、路由切换、会话切换时中止当前流 | 避免后台流继续写已销毁或已切换的消息 |
| P1 | Markdown 增量解析缓存最后稳定块，只重新解析未闭合尾块 | 减少长回答重复解析 |
| P1 | 对已结束消息使用稳定渲染，只让当前 pending 消息走流式路径 | 减少无关消息重算 |
| P1 | 为 `MessageList` 增加虚拟滚动或分段挂载 | 支持长会话 |
| P2 | 代码高亮按需异步加载 | 避免下载和解析成本进入首字路径 |
| P2 | 对多个 `ChartRenderer` 使用 `ResizeObserver + 防抖` | 减少全局 resize 监听和重排 |

---

## 8. 首字响应时间 TTFT

### 8.1 当前 TTFT 定义

项目已经实现 TTFT 计时器：[src/utils/telemetry.ts](src/utils/telemetry.ts)，并在 `useStreamReply` 的三条链路中埋入时点。

当前定义：

```text
TTFT         = 首个非空正文完成 Vue DOM 更新 - 用户提交进入 runReply
Network TTFT = 首个非空正文事件到达 - fetch 即将发出
Render TTFT  = 首次正文完成 Vue DOM 更新 - 首个非空正文事件到达
```

记录字段包括：

- `trace_id`
- `mode`：`chat` / `agent` / `knowledge`
- `model`
- `conversation_id`
- `is_new_conversation`
- `is_knowledge_bound`
- `request_start_at`
- `headers_at`
- `first_event_at`
- `first_non_empty_text_at`
- `first_render_at`
- `ttft_ms`
- `network_ttft_ms`
- `render_ttft_ms`
- `total_duration_ms`
- `chunk_count`
- `error_code`
- `user_stopped`

`markFirstRender()` 在 `nextTick` 中调用。它代表 Vue 已完成响应式更新和 DOM patch，是前端可稳定采集的渲染代理时间，不等于浏览器真正完成下一帧 paint。

### 8.2 当前感知层优化

项目已完成以下首字与感知优化：

- 发送后立即插入 assistant 占位气泡。
- 无内容时展示三点打字动画。
- 知识库检索阶段展示“正在检索知识库...”。
- 不等待整个响应完成，不使用人为逐字动画延迟。
- 普通 Chat / Agent 首条消息使用一体化接口，省掉“先创建会话，再发送消息”的一次串行 RTT。
- 首个正文 chunk 到达后进入 rAF 缓冲，在下一帧提交，不额外叠加定时器。
- Agent 知识库列表延迟到 `requestIdleCallback`，带问题直达发送时跳过预取，避免和首条消息争带宽。
- `ChartRenderer` 使用异步组件，纯文本对话不会为首字加载 ECharts。
- Markdown 已单独分包，不进入应用入口预加载。

这些优化主要缩短“用户点击到可见首字”的链路。模型排队和服务端首 token 仍可能占据 TTFT 的大部分时间，需要通过真实分位数据判断。

### 8.3 当前首字延迟来源

```text
用户提交
  ├─ 前端校验
  ├─ 收集附件
  ├─ push 用户消息和 assistant 占位
  ├─ POST 一体化 messages 接口，Fetch 建连
  ├─ 服务端鉴权/路由
  ├─ 首条消息时服务端创建会话/加载 context
  ├─ RAG 检索（知识库模式）
  ├─ 模型排队
  ├─ 模型首个 token
  ├─ 服务端 flush
  ├─ 网络传输
  ├─ SSE 分帧和 JSON 解析
  ├─ rAF 等待与 Vue 响应式更新
  └─ 首次 Markdown DOM 渲染
```

前端可直接优化的部分主要是：

- 首字之前不必要的并发请求。
- 首字渲染时不必要的复杂组件加载。
- 流式处理与滚动造成的微任务/布局开销。
- 长文本下 Markdown 全量重解析和 DOM patch。

服务端和网关侧还应重点检查：

- 是否立即 flush 响应头。
- 是否设置 `X-Accel-Buffering: no` 或等价代理缓冲关闭策略。
- RAG 检索能否并行。
- 是否先返回检索状态再等待模型首 token。
- 模型是否有排队监控。

### 8.4 TTFT 聚合看板（本轮已实现）

当前上报与聚合链路：

```text
createTtftTracker
  → markFetchStart / markHeaders / markFirstEvent / markFirstText
  → nextTick(markFirstRender)
  → finish
  → window.__AWS_TTFT__ 环形缓冲（最近 50 条）
  → window.dispatchEvent('aws:ttft')
  → POST /api/telemetry/ttft（keepalive）
  → 后端进程内 deque（最近 5000 条）
  → GET /api/telemetry/summary
  → 前端 /observability 看板（30 秒自动刷新）
```

看板当前展示：

- 窗口内流式请求量、完成数、异常数、用户停止数和成功率。
- TTFT、Network TTFT、Render TTFT 的 avg、P50、P90、P95、max。
- 普通 Chat、Agent、知识库三种模式的分组统计。
- `stream_*`、工具、检索、上传、页面等业务事件计数。
- 最近前端异常与异常来源、路由。

接口实现位于 `backend/api/telemetry.py`，查询接口要求 Bearer 登录。聚合时会跳过缺少时间、非法时间、超出窗口和非有限数值的坏记录，单条脏数据不会导致整个看板 500。

重要限制：

- 数据保存在 API 进程内存，重启即清空；多 worker 时各进程数据不共享。
- 当前是自研轻量观测，不是 Sentry/Prometheus/日志平台的替代品，没有持久化、告警、采样、版本趋势和跨服务查询。
- `trace_id` 已串联同一次流式的开始、完成/停止/异常和 TTFT，但尚未传到普通 API 与后端 generation 任务。
- `markFirstRender` 仍是 Vue `nextTick` 后的 DOM patch 代理指标，不是浏览器真实 paint。
- 上报失败会静默丢弃，没有离线队列。

### 8.5 TTFT 后续优化

| 优先级 | 优化 | 说明 |
| --- | --- | --- |
| P0 | 关联服务端 request/generation id | 区分建连、排队、首 token、代理缓冲和前端渲染 |
| P0 | 将进程内聚合迁移到持久化时序存储 | 支持多 worker、重启保留、趋势和告警 |
| P1 | 建立 SLO 与告警 | 例如按模式设置 P90/P95 阈值和错误率阈值 |
| P1 | 使用 PerformanceObserver 记录真实 paint | 与 `nextTick` 代理指标交叉校验 |
| P1 | 服务端首 token 后立即 flush | SSE 响应头和每帧都不得被代理缓冲 |
| P1 | Markdown 首字路径继续轻量化 | 首帧优先基础文本，稳定后再补齐复杂块 |
| P2 | 知识库检索进度细粒度化 | 让用户更早看到状态反馈，降低感知等待 |
| P2 | 按网络质量动态调整设计 | 弱网下优先保证首字，而非一次渲染复杂表格和图表 |

后续目标：

| 指标 | 建议先建立基线，再制定 SLO |
| --- | --- |
| TTFT P50 | 按模式分别观测 |
| TTFT P90/P95 | 重点优化长尾 |
| 流完成率 | 正常完成 / 请求总数 |
| 流中断率 | 按 network/stream/timeout/http 分类 |
| 用户停止率 | 观察是否因等待过久或内容错误 |
| 首字后卡顿率 | 结合 Long Task、掉帧和滚动延迟 |

---

## 9. 埋点设计现状

### 9.1 当前结论

项目已经有统一的轻量自研埋点模块 `src/utils/observability.ts`。事件通过 `sendBeacon` 发送，Beacon 不可用或返回失败时降级为带 `keepalive` 的 fetch；上报失败不会反向影响业务。

已接入事件：

| 分类 | 事件 | 关键属性 |
| --- | --- | --- |
| 页面 | `page_view` | path、route_name、from_path、navigation_failed |
| 认证 | `login_success`、`login_error`、`register_success`、`register_error` | duration_ms、error_message |
| 会话 | `conversation_create` | mode、conversation_id、is_integrated |
| 消息 | `message_send` | mode、content_length、attachment_count、is_new |
| 流式 | `stream_start` | mode、is_new_conversation、is_knowledge_bound、file_count |
| 流式 | `stream_complete`、`stream_stop`、`stream_error` | mode、conversation_id、error_code、error_message、trace_id |
| Agent | `tool_start`、`tool_result` | tool、status、duration_ms |
| 知识库 | `retrieval_result` | source_count、duration_ms |
| 上传 | `upload_start`、`upload_success`、`upload_error` | name_length、size、duration_ms、error_message |
| 异常 | `frontend_error` | source、route、error_name、error_message、error_stack |

治理措施：

- 事件包含 `event_id`、`session_id`、`release`、`route`、`user_id_hash` 和可选 `trace_id`。
- 用户标识使用内部 id 或邮箱哈希，不直接上报邮箱明文。
- 递归过滤 `password`、`token`、`email`、`content`、`prompt`、`filename` 等敏感字段，数组和嵌套对象有深度/长度上限。
- 同一条前端错误 1.5 秒内按 source + name + message 指纹去重。
- 客户端每分钟最多上报 300 条，防止异常风暴压垮后端。
- 前端字段允许先行扩展，后端用 Pydantic `extra="allow"` 接收，不因新增诊断字段直接 422。

### 9.2 业务埋点仍建议补齐

- 页面停留时长、会话漏斗和用户留存分析。
- Web Vitals（LCP、CLS、INP、TTFB）和 Long Task。
- 埋点采样率、离线重试队列和上报成功率。
- 事件 schema 版本化、数据字典和产品侧指标口径。
- 生产环境是否允许采集、用户告知和数据保留周期。

埋点原则：

- 不采集完整 prompt、回答、文件名和 token。
- 用户标识使用内部 user id 或哈希值，不直接上报邮箱。
- 内容长度使用区间或长度值，不上报原文。
- 流式事件要有统一 trace id，串联创建会话、发送、首字、完成和异常。
- 埋点失败不能影响主业务。

---

## 10. 异常监控现状

### 10.1 已实现

| 层 | 当前处理 |
| --- | --- |
| axios 请求 | 超时、401、403、404、500、断网、业务错误 toast；尚未全部归一为 telemetry error |
| Fetch 流 | network/http/stream/timeout 分类，并上报 `stream_error` |
| UI 流错误 | 消息下方持久错误条 + 重试按钮 |
| 用户停止 | AbortError 静默处理 |
| Agent | 异常时收尾步骤和工具卡 |
| 知识库 | 后端 `error` 事件显示在消息内 |
| 上传 | 单项标红，全局 toast |
| 网络状态 | `online/offline` 事件显示断网提示 |
| Vue 全局 | `app.config.errorHandler` 上报组件、info 和错误栈 |
| JS 全局 | `window error` 与 `unhandledrejection` 上报 |
| 路由 | `router.onError` 上报目标路由，`afterEach` 记录 `page_view` |
| Fetch 流 | 非停止错误进入 `frontend_error` 之外的结构化 `stream_error`，并关联 `trace_id` |
| 上报治理 | 错误指纹去重、每分钟限流、敏感字段过滤 |

### 10.2 仍存在的缺口

- 组件级 Error Boundary。
- 跨页面/跨刷新的错误聚合、采样和告警。
- Source Map 上传与线上堆栈还原。
- Web Vitals 和 Long Task 采集。
- 普通 API 错误率、慢请求与完整前后端 trace。
- 看板数据持久化、多 worker 聚合和权限细分。

### 10.3 当前监控边界

当前 `vite.config.ts` 的生产压缩配置仍只启用 `dropDebugger`，没有全面清理 console。区别在于：

- 运行时异常和核心业务事件已经通过结构化 telemetry 上报，不再只依赖 console。
- console 仍用于开发排查和少量兜底，不能作为生产告警数据源。
- 当前后端缓存是进程内的，生产多 worker 时看板只反映收到该请求的 worker。
- telemetry 写接口无 Bearer 鉴权，需要网关限流、来源校验和容量预算，避免被公开刷写。

接入正式 APM 后，应统一治理 console：业务异常只走结构化上报，生产包只保留经过脱敏的必要错误，并将当前自研 adapter 替换为 Sentry/OpenTelemetry 等后端。

### 10.4 异常监控当前架构

```text
Vue runtime error
  ├─ app.config.errorHandler
  ├─ router.onError
  └─ component boundary
JS runtime
  ├─ window error
  └─ unhandledrejection
Network
  ├─ axios request/response interceptor
  └─ stream error taxonomy
Performance
  ├─ Web Vitals
  ├─ Long Task
  ├─ resource timing
  └─ custom TTFT
          │
          ▼
  telemetry client（当前已实现）
  ├─ PII redaction（已实现）
  ├─ dedupe + rate limit（已实现）
  ├─ sampling（未实现）
  ├─ retry queue（未实现）
  └─ trace correlation（流式链路已实现，普通 API 未完成）
```

建议字段：

```text
event_id
trace_id
release
environment
route
user_id_hash
error_type
error_code
message
stack
component
request_url_template
http_status
duration_ms
network_online
```

### 10.5 全局错误兜底建议

应用入口应至少增加：

```ts
app.config.errorHandler = (error, instance, info) => {
  // 上报并保留 Vue 组件栈、route、trace id
}

window.addEventListener('error', ...)
window.addEventListener('unhandledrejection', ...)
router.onError(...)
```

流式错误要单独保留 `StreamError.code`、`received`、`chunkCount` 和首个 chunk 时间，不能只作为普通 JS Error 上报。

---

## 11. 组件封装与复用

### 11.1 布局组件

| 组件 | 职责 |
| --- | --- |
| `AppLayout` | 已登录三段式布局、用户信息刷新、flush page 支持 |
| `AuthLayout` | 登录页品牌展示和右侧表单容器 |
| `AppSidebar` | 导航、会话列表、无限滚动、用户信息 |
| `AppHeader` | 搜索、通知、用户菜单 |

### 11.2 Chat 组件

| 组件 | 职责 | 复用情况 |
| --- | --- | --- |
| `ChatWorkspace` | Chat/Agent/Knowledge 共享编排层 | 三模式复用 |
| `ChatView` | 普通聊天入口和知识库问答入口 | 页面级 |
| `AgentView` | Agent 入口 | 页面级薄封装 |
| `KnowledgeView` | 知识库上下文加载与问答入口 | 页面级 |
| `ChatHeader` | 会话标题和模式徽标 | 可复用 |
| `ChatWelcome` | 欢迎态和能力建议卡 | 按模式配置 |
| `MessageList` | 按角色分发消息 | 可复用 |
| `UserMessage` | 用户气泡、附件和复制 | 可复用 |
| `AssistantMessage` | 检索态、Agent/普通渲染、错误条、重试 | 可复用 |
| `AgentMessageBubble` | Agent 步骤、工具、Markdown、图表组合 | Agent 使用 |
| `AgentSteps` | 执行步骤列表 | 可复用 |
| `ToolCard` | 工具状态、参数和结果 | 可复用 |
| `ChartRenderer` | ECharts 初始化、下载、resize；由 `defineAsyncComponent` 延迟加载 | 可复用 |
| `MarkdownContent` | 基于 `markdown-it` 的 Markdown 渲染、代码复制 | 可复用 |
| `SourceReferenceList` | 知识库引用来源 | 可复用 |
| `WebSearchSources` | 联网搜索结果与安全 URL 校验 | 可复用 |
| `ChatInputBar` | 输入、发送/停止、上传入口、插槽 | 可复用 |
| `FileUploader` | 选择、上传、进度、附件 chips | 通用 |
| `RobotMark` | AI 图标 | 可复用 |

### 11.3 组件封装模式

项目主要使用以下模式：

- Props 输入、Emit 输出。
- `v-model` 双向绑定。
- 具名插槽扩展布局。
- `ref + defineExpose` 暴露选择文件等命令式能力。
- 模式配置通过 `useChatMode` 统一。
- 页面级 Key 重置知识库问答组件。
- Element Plus 模板组件和函数式 API 由编译期插件按需注入，不再全局注册整个库。

### 11.4 组件层问题

- `ChatWorkspace` 过大，建议拆为：
  - `useChatConversationActions`
  - `AgentToolPicker`
  - `AgentKnowledgePicker`
  - `ChatScrollController`
  - `ChatAttachmentController`
- `AgentStep` 和 `ToolInvocation` 在多个 SFC 中重复定义，建议移到 `components/chat/types.ts`。
- `ToolCard` 和 `useStreamReply` 各自维护工具名中文映射，可能漂移。
- 知识库列表和详情页面过大，弹窗、上传区、文档表、状态标签可拆成子组件。
- `ChatWorkspace` 仍未把滚动控制器、附件控制器、Agent 选择器和流生命周期完整拆开。
- 消息列表没有虚拟化，超长会话的 DOM 和 Markdown 节点会持续累积。

---

## 12. 工具函数与基础能力

### 12.1 全局工具

#### `src/utils/request.ts`

| 导出 | 用途 |
| --- | --- |
| `ApiResult` | 统一响应信封 |
| `StreamFormat` | SSE/NDJSON |
| `StreamErrorCode` | 流式错误分类 |
| `StreamError` | 带 code/received 的错误类型 |
| `request` | 泛型请求 |
| `get/post/put/patch/del` | HTTP 方法 |
| `download` | 文件下载 |
| `upload` | 文件上传与进度 |
| `StreamOptions` | signal/format/timeout/idleTimeout，以及 TTFT、响应头、SSE frame 回调 |
| `stream` | 流式 AsyncGenerator，读取 generation 响应头并逐帧回调 |

#### `src/utils/rsa.ts`

| 导出 | 用途 |
| --- | --- |
| `setPublicKey` | 设置后端公钥 |
| `hasPublicKey` | 判断公钥是否设置 |
| `rsaEncrypt` | RSA-OAEP 加密并 Base64 |

#### `src/utils/markdown.ts`

| 导出 | 用途 |
| --- | --- |
| `MarkdownSegment` | 文本 HTML 片段 / 代码块片段的类型 |
| `parseMarkdown` | 基于 `markdown-it` 解析正文，保留表格、代码、标题和安全链接 |

#### `src/utils/telemetry.ts`

| 导出 | 用途 |
| --- | --- |
| `TtftMode` | 三种对话模式的指标维度 |
| `TtftMeta` / `TtftRecord` | tracker 输入和上报记录类型 |
| `createTtftTracker` | 记录 fetch、响应头、首事件、首字、首帧和完成时点 |
| `TtftTracker` | tracker 返回类型 |

#### `src/utils/streamParser.ts`

| 导出 | 用途 |
| --- | --- |
| `StreamFrame` | 统一 SSE/NDJSON 帧的 data/event/id 结构 |
| `StreamParser` | `push()` 增量输入和 `finish()` 尾部提交接口 |
| `createStreamParser` | 按传输格式创建 SSE 或 NDJSON 状态机 |

#### `src/utils/generationRecovery.ts`

| 导出 | 用途 |
| --- | --- |
| `PendingGeneration` | generation id、会话 id、模式、开始时间、已消费事件 offset 和取消意图 |
| `savePendingGeneration` | 流开始后写入 `sessionStorage` |
| `updatePendingConversation` | 后端回传会话 id 后更新记录 |
| `updatePendingProgress` | 异常收尾时保存已消费事件位置 |
| `markPendingCancellation` | 记录用户已停止但取消接口尚未确认 |
| `listPendingGenerations` | 按模式和会话筛选全部并行待恢复任务 |
| `loadPendingGeneration` / `clearPendingGeneration` | 30 分钟内读取、按 generation id 安全清理 |

#### `src/utils/observability.ts`

| 导出 | 用途 |
| --- | --- |
| `trackEvent` | 业务事件、页面事件和流式事件上报 |
| `trackError` | 全局异常统一归一、指纹去重和错误级别上报 |
| `sanitizeTelemetryProperties` | 递归过滤敏感字段与超长值 |
| `installObservability` | 安装 Vue、window、unhandledrejection 和 router 监听 |

### 12.2 Composable

| Composable | 输出 |
| --- | --- |
| `useChatMessages` | messages、input、attachments、历史加载、DTO 映射、uid/time/file size |
| `useStreamReply` | loading、stop、dispose、runReply、recoverPendingGeneration、活动请求互斥、rAF 批处理、TTFT 标记和三链路收尾 |
| `useChatMode` | 模式文案、建议卡、占位符、工具选择、当前会话类型 |

### 12.3 API 层

| 文件 | 能力 |
| --- | --- |
| `api/auth.ts` | 公钥、注册、登录、当前用户 |
| `api/conversation.ts` | 会话 CRUD、历史消息、普通/Agent 流；首条消息支持一体化创建 |
| `api/generation.ts` | generation 快照查询、主动取消、指定 offset 续传 |
| `api/file.ts` | 文件上传 |
| `api/knowledgeBase.ts` | 知识库与文档 CRUD |
| `api/knowledgeChat.ts` | 知识库问答流与来源类型 |
| `api/telemetry.ts` | TTFT 聚合摘要查询和看板类型 |

### 12.4 重复工具

以下逻辑在多个文件中重复：

| 能力 | 当前位置 | 建议 |
| --- | --- | --- |
| 文件大小格式化 | `FileUploader`、`useChatMessages`、知识库详情页 | 提取 `utils/format.ts` |
| 日期/时间格式化 | 知识库列表、详情、聊天消息 | 提取统一时间工具 |
| 工具名到图标/中文名映射 | `useStreamReply`、`ToolCard` | 提取 `chat/toolMeta.ts` |
| 扩展名/文件类型判断 | `SourceReferenceList`、上传校验 | 提取文件工具 |
| HTTP 安全 URL 校验 | `WebSearchSources` 内部 | 可提升为通用 safeUrl 工具 |

### 12.5 可复用模块产出

| 模块 | 当前价值 | 进一步产品化方向 |
| --- | --- | --- |
| 请求封装 | JSON、上传、下载、流式统一 | 抽成内部 npm 包或 `shared/request` |
| SSE/NDJSON 解析 | 已独立为 `streamParser`，有协议单测 | 补 `stream()` Fetch/Reader 集成测试 |
| `useStreamReply` | 三模式流式状态机、请求互斥和生命周期收尾 | 抽象成通用 `useAIStream` |
| 可观测性模块 | 通用事件、错误去重、PII 过滤和限流 | 抽成可替换 APM adapter |
| `FileUploader` | 通用上传进度 UI | 支持大小/类型策略、取消上传、重试 |
| `MarkdownContent` | 已迁移到 `markdown-it`，保留项目样式与代码复制 | 增加增量缓存，避免每帧全量解析 |
| `SourceReferenceList` | RAG 来源 UI | 与后端 chunk 契约统一 |
| `ToolCard` | Agent 工具可视化 | 通过工具注册表扩展 |
| `ChartRenderer` | ECharts 按需注册 | 改为异步加载和统一 resize |
| 设计 token | `--aws-*` | 形成主题切换和暗色模式基础 |
| `WebSearchSources` | URL 白名单与去重 | 形成外部链接安全渲染组件 |
| `markdown-it` 封装 | 安全 Markdown 与代码片段拆分 | 增加增量 token 缓存和插件白名单 |
| TTFT tracker + summary API | 首字专项性能、分位聚合与看板 | 接入持久化时序存储和告警 |

---

## 13. 性能优化现状

### 13.1 已做优化

- 所有页面路由懒加载。
- Vite 按 Vue、Element Plus、ECharts、其他 vendor 拆 chunk。
- JS/CSS 内容哈希。
- CSS 代码分割。
- Oxc 压缩；生产移除 debugger。
- Element Plus 改为自动按需导入，JS 从 822.66 KB 降到 202.59 KB，CSS 从 369.68 KB 降到 98.82 KB。
- 普通 Chat / Agent 首条消息使用一体化接口，减少一次串行 RTT。
- 流式正文使用 `requestAnimationFrame` 按帧合并。
- ECharts 组件改为 `defineAsyncComponent`，图表出现时才加载。
- `markdown-it` 单独分包，不进入入口预加载。
- 已采集 TTFT、Network TTFT 和 Render TTFT。
- Agent 知识库列表延迟到浏览器空闲时加载。
- ECharts 按需注册图表和组件，而不是全量引入。
- lucide 图标按组件导入，可利用 tree shaking。
- 长会话列表使用分页加载。
- 知识库轮询在终态自动停止。
- 输入框高度有最大值。
- 图片和装饰基本使用 CSS/SVG，没有大图资源。
- 系统字体栈，无远程字体请求。

### 13.2 主要性能风险

| 风险 | 位置 | 影响 |
| --- | --- | --- |
| Element Plus 仍入口预加载 | `dist/index.html` | 首屏仍承担约 66.6 KB gzip JS 和 13.1 KB gzip CSS |
| ECharts 首次出现图表时加载 | `AgentMessageBubble → ChartRenderer` | 不再阻塞纯文本聊天，但首次生成图表会有异步加载等待 |
| Markdown 每帧全量解析 | `MarkdownContent` | 长回答后段 CPU 和 DOM patch 成本持续上升 |
| 无虚拟列表 | `MessageList`、侧栏 | 超长会话 DOM 数量持续增长 |
| 每图表一个 window resize 监听 | `ChartRenderer` | 多图表时重复重排 |
| 轮询可能重叠 | `knowledgeBase` | 慢请求下并发和状态抖动 |
| 消息历史一次性加载 | `useChatMessages` | 超长会话首开和内存压力 |
| 全局 reload 登出 | `AppHeader` | 丢失 SPA 体验和缓存，增加重新加载成本 |
| 恢复快照单进程 | `generation_manager.py` | 进程重启或多 worker 会导致部分任务无法续接 |
| 观测数据不持久 | `api/telemetry.py` | 重启清空，多 worker 不共享 |

### 13.3 建议优化顺序

#### 本轮已完成

1. 页面卸载、路由切换和会话切换时中止正在进行的流。
2. 自动滚动增加“用户是否仍在底部”的判断。
3. 把普通 Chat 附件 `fileIds` 真正传入流式请求，或明确隐藏普通 Chat 上传入口。
4. 清理 ESLint 阻断项，恢复完整质量门禁。
5. SSE/NDJSON 协议解析状态机与流式状态机测试。
6. TTFT 聚合、P50/P90/P95 看板、全局异常和业务事件上报。
7. generation id 绑定、任务快照、断线恢复和 SSE 事件回放。

#### P0：下一步低风险高收益

1. 把 telemetry 写入改为网关限流 + 来源校验，生产环境接入持久化时序存储。
2. 普通 API 错误和慢请求接入统一 telemetry 事件。
3. 建立 hidden sourcemap 上传和 release/commit 关联。

#### P1：中风险结构性优化

1. Markdown 增量缓存，只重算未闭合尾段。
2. 消息列表虚拟化或按窗口分段渲染。
3. `ChartRenderer` 改用 `ResizeObserver`，按图表实例管理。
4. 知识库轮询增加 in-flight 锁。
5. 降低 `chunkSizeWarningLimit`，为 Element Plus、ECharts 和 Markdown 建立体积预算。
6. Web Vitals、Long Task 和服务端 generation id 全链路追踪。

#### P2：长期工程化

1. 抽出通用 AI 流式 SDK。
2. 建立组件 Storybook 或独立演示页。
3. 统一格式化、工具元数据和时间处理。
4. 引入性能预算和 bundle analyzer。
5. 为大模型消息增加后台任务恢复能力。

---

## 14. 打包配置与产物分析

### 14.1 Vite 构建配置

核心文件：[vite.config.ts](vite.config.ts)

| 配置 | 当前值 | 评价 |
| --- | --- | --- |
| `target` | `es2015` | 兼容性较宽，体积不是最激进 |
| `minify` | `oxc` | 构建速度快 |
| `cssMinify` | `lightningcss` | 合理 |
| `cssCodeSplit` | `true` | 有利于页面 CSS 按需加载 |
| `assetsInlineLimit` | `4096` | 常规值 |
| `reportCompressedSize` | `true` | 可观察 gzip |
| `chunkSizeWarningLimit` | `1000 KB` | 阈值偏高，588 KB ECharts 不会告警 |
| `sourcemap` | `false` | 体积小，但不利于线上堆栈还原 |
| `dropConsole` | 未开启 | `dist` 中仍存在 console；缺少监控，但也没有被压缩配置统一治理 |
| `dropDebugger` | 生产开启 | 合理 |
| Element Plus resolver | AutoImport + Components | 组件、函数式 API 和样式按需注入 |
| `codeSplitting` | Markdown/Vue/Element Plus/ECharts/vendor | 分组思路合理 |

### 14.2 当前分包优点

- 框架、UI 库、图表库、其他 vendor 分开，便于缓存。
- Markdown 单独成包，不进入入口预加载。
- ECharts 虽仍是大包，但通过异步组件从 Chat 首屏静态依赖中移出。
- 页面类型、详情页、布局均形成独立 chunk。
- 内容 hash 有利于长缓存。
- CSS 按页面拆分，避免所有页面样式合并成一个巨大文件。

### 14.3 当前分包问题

- Element Plus 已按需化，但仍被入口依赖，`dist/index.html` 继续 preload 约 66.6 KB gzip JS。
- ECharts 首次出现图表时才加载，纯文本聊天不再承担约 200 KB gzip。
- Markdown 首次进入聊天路由时加载，约 41.5 KB gzip。
- `vendor` 包含 axios、lucide 等，仍约 48.3 KB gzip。
- `chunkSizeWarningLimit=1000` 让多数大包低于告警线。
- 没有 bundle visualizer、CI 体积预算或 PR 体积对比。

### 14.4 首屏加载链路

当前 `dist/index.html` 会预加载：

- `rolldown-runtime`
- `vue-vendor`
- `objectWithoutProperties`
- `vendor`
- `element-plus`
- `auth`
- Element Plus CSS
- 入口 CSS

Markdown、ECharts 和 ChatWorkspace 不再出现在入口 preload 中。首屏仍不是只有 Vue runtime：Element Plus 和认证模块继续进入关键路径，但 Element Plus 已按需化。

### 14.5 首屏优化建议

本轮已完成：

- Element Plus 按需导入。
- ECharts 通过异步组件延迟加载。
- Markdown 单独分包。
- Agent 知识库列表延迟预取。
- 首条消息一体化创建会话。

仍需继续：

| 优先级 | 措施 | 预期收益 |
| --- | --- | --- |
| P0 | 移除或延迟非首屏 `auth` 依赖 | 缩短入口依赖链 |
| P1 | 降低 `chunkSizeWarningLimit` 到 500-600 KB | 让大包在 CI 中可见 |
| P1 | 服务端启用 Brotli/Gzip + 长缓存 | 减少二次访问网络体积 |
| P1 | 为入口 HTML 增加轻量静态 loading shell | 减少 JS 下载期间白屏 |
| P1 | 审查 Element Plus 入口使用面 | 进一步降低公共 UI chunk |
| P2 | 预获取常用路由资源 | `workspace`、`chat` 切换更快 |
| P2 | PR 构建体积预算 | 防止包体回退 |
| P2 | `hidden` sourcemap + 上传监控平台 | 线上可定位且不公开源码 |

### 14.6 部署侧建议

- 静态资源使用 `Cache-Control: public, max-age=31536000, immutable`。
- HTML 使用短缓存或 `no-cache`。
- 开启 Brotli，退化为 Gzip。
- 确认 API 和 SSE 网关未统一缓冲。
- 确认反向代理对长连接空闲时间、响应头和 chunked transfer 的配置。
- 若使用 CDN，确认流式接口不被缓存或缓冲。

---

## 15. 首屏加载与运行时体验

### 15.1 当前首屏体验

- `index.html` 没有首屏 skeleton 或静态品牌占位。
- 在入口 JS、Vue、按需 Element Plus 和 CSS 下载完成前，页面主体可能保持空白。
- 路由页面懒加载后，页面级 chunk 还需二次加载。
- Markdown 和 ECharts 已退出入口关键路径，聊天首屏比修复前更轻。
- AppLayout 首次进入会请求当前用户，但页面不会等待该请求完成。
- 工作台会拉取最近会话；知识库列表会拉取知识库。
- Agent 知识库列表已延迟到空闲时请求。
- 系统字体栈避免了字体 FOIT/FOUT。

### 15.2 建议采集的首屏指标

```text
TTFB
FCP
LCP
CLS
INP
资源总量
入口 JS/CSS 体积
路由 chunk 首次到达时间
页面可交互时间
```

### 15.3 首屏优化清单

| 优化 | 说明 |
| --- | --- |
| 静态应用壳 | `#app` 内提供简单品牌 loading，Vue 挂载后替换 |
| 审查 Element Plus 入口依赖 | 按需后仍有 66.6 KB gzip 在 preload，需要继续确认哪些首屏组件必须同步 |
| 路由级预取 | 侧栏 hover/visible 时预取对应页面 |
| 流式首字轻量渲染 | 避免首个 fragment 因复杂 Markdown 结构触发长任务 |
| API 预连接 | 按实际后端域名增加 `preconnect`，需避免错误域名 |
| 缓存策略 | 内容 hash 资源强缓存 |
| 资源提示审计 | 去除关键路径上不必要的 `modulepreload` |
| 页面骨架 | 工作台和知识库列表加载时使用 skeleton，减少 CLS |

---

## 16. 工程质量与测试

### 16.1 构建

```text
pnpm build-only
结果：通过
转换模块：4141
构建时间：约 4.68 秒
```

### 16.2 单元测试

```text
pnpm exec vitest run
结果：6 个测试文件通过，48 个用例通过
```

当前测试覆盖：

- `WebSearchSources`：URL 去重、不安全协议阻断、缓存标识、畸形结果和在 ToolCard 中的集成。
- `parseMarkdown`：代码块拆分、流式未闭合代码围栏、表格与行内代码、兼容标题规则、原始 HTML 转义、安全链接属性和 `javascript:` 拒绝。
- `streamParser`：SSE 跨 chunk、LF/CRLF、多行 data、event/id、注释、末尾残帧、`[DONE]` 和 NDJSON。
- `useStreamReply`：普通 Chat、Agent 工具状态、知识库检索状态、异常保留部分内容、主动停止、取消接口失败保留、联网重试取消、页面切换丢弃旧流、重复请求互斥、generation id 绑定、刷新重放、并行任务恢复、Agent/知识库续传和终态回查。
- `generationRecovery`：同一模式多记录保存、按会话筛选、会话 id 更新、offset 更新、待取消标记、旧 v1 迁移、过期清理和 generation id 防误删。
- `observability`：敏感字段过滤、用户标识哈希、业务事件结构和错误去重。

### 16.3 TypeScript 类型检查

`pnpm type-check` 当前通过，`vue-tsc` 无错误。此前 `FileUploader` 可能 undefined、`doc.filename` 字段错误、未使用导入等问题已经修复。

### 16.4 ESLint

`pnpm exec eslint .` 当前：

- 0 个 error。
- 49 个 warning。

warning 主要类别：

- Vue 模板属性换行、HTML 自闭合和单行内容换行。
- 少量历史页面缩进和格式规则。

阻断项已经清零，但 warning 仍应通过增量治理或统一 `eslint --fix` 清理。CI 不应允许 warning 继续无预算增长。

### 16.5 oxlint

`pnpm exec oxlint src`：

- 通过，无告警。

### 16.6 测试缺口

本轮已经覆盖 SSE 分帧、三种模式状态机、停止保留部分内容、取消接口失败后的待取消重试、过期流丢弃、请求互斥、generation id 绑定、按 generationId 多记录恢复、普通/Agent/知识库续传和终态回查。当前为 6 个测试文件、48 个用例。仍缺少：

- `stream()` 请求层的 Fetch/Reader 集成测试，包括空闲超时与用户 abort 区分。
- HTTP 401 流式响应和 reader 读取中断测试。
- rAF 批处理多 chunk 同帧合并、异常时 flush 和卸载时 flush。
- `ChatWorkspace` 级别的刷新挂载、online 事件与路由卸载集成测试。
- 服务端多 worker、Redis 事件回放和进程重启恢复测试。
- 附件上传成功、失败、删除和并发状态。
- 知识库轮询启动、停止和错误恢复。
- TTFT tracker 的时点、错误维度、重复 finish 和上报失败。
- 后端 summary 的认证、限流和多 worker 差异集成测试。

### 16.7 质量门禁建议

```text
PR 必过：
  type-check
  eslint
  oxlint
  vitest
  build

PR 增量要求：
  核心流式代码覆盖率
  包体预算
  新增埋点 schema 校验
```

注意：当前 `pnpm lint` 自带 `--fix`，不适合作为只读 CI 检查命令。CI 应运行不带 `--fix` 的 ESLint。

---

## 17. 其他工程风险与功能不一致

| 风险 | 位置 | 说明 | 建议 |
| --- | --- | --- | --- |
| 恢复缓存仅单进程 | `generation_manager.py` | 进程重启、多 worker 或实例切换后任务不可恢复 | Redis Stream / 持久化 generation 表 |
| 观测写入接口无 Bearer | `api/telemetry.py` | Beacon 不便携带 Authorization，公开写接口可能被刷写 | 网关限流、来源校验、容量预算 |
| 看板仅单进程 | `api/telemetry.py` | 多 worker 数据分裂，重启丢失 | Prometheus/时序库/日志平台 |
| Axios 错误未统一归一 | `request.ts` | 用户能看到 toast，但并非每类 API 错误都进入 telemetry | 在响应拦截器增加结构化 api_error |
| 搜索入口未实现 | `AppHeader.vue` | 只打印 console | 明确隐藏或接入搜索 |
| 工作流占位 | `workflow.vue` | 页面只显示 `workflow` 文本 | 设置 Coming Soon 或功能开关 |
| 生产 console 未完全治理 | `vite.config.ts` / 各模块 | 调试日志仍可能进入生产包 | 接入正式 APM，统一清理或结构化 console |
| Source Map 关闭 | `vite.config.ts` | 线上错误难以还原 | 使用 hidden sourcemap 并上传 |
| 大文件组件 | 知识库详情/列表 | 单文件 800-1400 行 | 按弹窗、上传、表格、状态区域拆分 |

---

## 18. 建议的分阶段落地路线

### 阶段 0：恢复质量门禁（本轮已完成）

- ESLint error 从 12 个降到 0 个，warning 仍有 49 个。
- SSE/NDJSON 解析器和三种流式状态机已有测试。
- type-check、oxlint、前端单测、后端测试和生产构建已验证。

验收：

```text
type-check 通过
eslint 通过
oxlint 通过
vitest 通过
build 通过
```

### 阶段 1：流式与安全兜底（本轮已完成主体）

- 组件卸载、路由切换、会话切换时只断开本地消费者，不删除后台生成。
- 请求对象持有消息引用和 conversationId，旧请求不能写入新会话。
- SSE 兼容 LF/CRLF、event、id、注释和末尾残帧。
- `mergeSignals` 请求结束后移除监听器。
- 普通 Chat 的 `fileIds` 已进入请求体。
- 智能滚动已实现。
- generation id 从响应头/首帧绑定，`sessionStorage` 按 generationId 保存多条恢复记录。
- 页面刷新、联网恢复和终态回查已经接入；用户停止与消费者断开已经区分。

剩余：多 worker/多实例事件存储、幂等键、主动退避重试。

### 阶段 2：可观测性（本轮已完成轻量闭环）

- 页面、认证、会话、消息、流式、工具、检索、上传核心事件已接入。
- `app.config.errorHandler`、window error、unhandledrejection、router error 已接入。
- stream 错误已按错误级别上报。
- TTFT P50/P90/P95 聚合和 `/observability` 看板已接入。

剩余：正式 APM、持久化、告警、Web Vitals、Long Task、hidden sourcemap、release/commit 关联。

### 阶段 3：继续压缩首屏与流式渲染成本，3-5 天

- 审查 Element Plus 入口使用面，评估 `auth` 是否延迟。
- Markdown 增量缓存。
- 重设 chunk 体积告警阈值。
- 引入 bundle visualizer 和 PR 体积预算。

### 阶段 4：结构性重构，1-2 周

- 拆分 `ChatWorkspace`。
- 拆分知识库列表/详情页面。
- 消息列表虚拟化。
- 统一格式化、工具元数据、时间和 URL 工具。
- 建立通用 AI streaming 模块。
- 将当前单进程后台流与恢复机制迁移到 Redis Stream/持久化任务表。

---

## 19. 推荐目标架构

```text
Views
  └─ 只负责路由上下文、页面加载、权限和页面级布局

Feature
  ├─ ChatFeature
  ├─ AgentFeature
  ├─ KnowledgeFeature
  └─ 每个 Feature 自带组件、composable、类型、事件 schema

Domain
  ├─ message
  ├─ conversation
  ├─ tool
  ├─ retrieval
  └─ streaming

Infrastructure
  ├─ http client
  ├─ stream client
  ├─ telemetry
  ├─ storage
  └─ formatter

Design System
  ├─ tokens
  ├─ primitives
  └─ shared components
```

建议把“流式处理”从页面行为提升为领域能力：

```text
StreamTransport
  ├─ fetch + reader
  ├─ SSE/NDJSON parser
  ├─ abort/timeout
  └─ trace

StreamSession
  ├─ conversation_id
  ├─ request_id
  ├─ status
  ├─ chunks
  ├─ ttft
  └─ error

StreamView
  ├─ pending
  ├─ content buffer
  ├─ render scheduling
  └─ finalize
```

这样将来若增加 WebSocket 或任务恢复，不需要改动业务页面。

---

## 20. 最终判断

该项目不是简单的 Vue 页面工程，而是已经具备 AI 应用前端的基础框架：

- 请求与流式协议抽象比较完整。
- 三种 AI 对话模式有统一编排。
- 中断、超时、部分内容保留、重试、generation 快照和事件回放都有处理。
- 首条消息一体化创建会话、rAF 批处理和 TTFT 采样已经落地。
- Element Plus 按需加载、ECharts 异步加载和 Markdown 分包已经落地。
- `markdown-it` 替换了自定义解析器，保留现有功能并增加安全测试。
- Agent 工具、知识库来源和图表结果都有对应 UI。
- 构建、路由懒加载和代码拆分已进入工程实践。

本轮已经把最优先的三项从待办推进到已实现：

1. ESLint error 清零，SSE/NDJSON 与三模式流式状态机已有测试。
2. 流式请求具备活动请求互斥、会话绑定、页面/切换消费者断流和统一结束状态。
3. TTFT 聚合看板、全局异常和核心业务事件已经接入。
4. generation id、刷新恢复、联网续接、用户主动取消和终态历史回退已经闭环。

下一阶段重点是：

5. 把单进程 generation 事件缓存迁移到 Redis Stream/持久化任务表。
6. 把当前单进程轻量看板接入生产级持久化监控，补来源校验和限流。
7. 继续降低 Markdown 全量重解析和长列表的 CPU/布局成本。
8. 审查 Element Plus 入口依赖和剩余公共包体积，建立持续体积预算。

前四项本轮已经从“待办”变成可运行实现和可重复验证的质量门禁。当前版本已经越过“只有可演示功能”的阶段，下一步重点是把单进程任务与观测能力升级为生产级基础设施，并继续优化长文本渲染和首屏体积。

