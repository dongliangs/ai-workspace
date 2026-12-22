# AI 智能工作台网页读取验收报告

分支 `v0.4-benchmarking`，基线提交 `27e60fa4`。

**验收结论**　真实公网抓取、模拟模型的聊天链路、前端组件与自动化回归均通过。尚未在登录后的浏览器中调用真实 DeepSeek 核对最终摘要质量。

## 使用方式

在普通聊天或 Agent 中发送 `https://example.com/`，默认提示模型用中文概括页面。也可发送「请用两句话说明 https://example.com/ 的用途」。Agent 默认允许读取网页。手动指定工具时需勾选「读取网页」。知识库问答仍按所选知识库检索。

遇到登录或验证页时，可在浏览器复制自己能查看的正文，发送「仅分析正文：请提取以下职位的技能要求」并附上正文。前缀会跳过链接自动读取，正文仍按普通消息处理。

## 验证记录

| 验收项 | 验证方法与结果 |
| --- | --- |
| 公网 HTTPS | 实际调用后端工具读取 example.com，标题为 Example Domain，正文 156 个字符，未截断 |
| 网页解析 | 模拟 HTML 和 gzip 纯文本，成功提取标题与正文，滤除脚本。仅含脚本的空页返回明确提示 |
| 访问范围 | 模拟凭据网址、非标准端口、回环地址、非公网解析结果以及转向内网的重定向，均被拒绝 |
| 请求和资源限制 | 模拟相对重定向，校验连接地址、Host 与 TLS 主机名。验证 HTTP 403、PDF 和声明超限的响应会返回提示 |
| 普通聊天 | 模拟模型和数据库写入，确认只读取当前消息中的链接，模型收到正文，流式事件依次为 start、delta、done |
| Agent | 模拟模型并执行真实工具调度，验证手动工具范围、执行事件及正文与来源元数据的分离 |
| 前端 | 组件测试验证标题、来源链接、内容截断提示和非法链接过滤 |
| 访问受限 | 用模拟响应验证 401、403、503、HTTP 200 验证页、职位页跳转到验证入口、正常文章和正文前缀。职位页使用合成样例，未验证真实职位正文 |
| 限流 | 模拟 HTTP 429 和 Retry-After 120 秒，10 秒后再次提交显示剩余 110 秒，等待结束后恢复读取。冷却记录仅在当前服务进程生效 |
| 回归与构建 | 本轮后端 151 项通过（含 22 项网页专项）。此前前端 56 项通过，生产构建、类型检查、改动文件 ESLint 错误检查及 oxlint 通过 |

后端测试输出包含既有 Pydantic 配置与 pytest-asyncio 默认作用域弃用提示。

## 范围与限制

- 点击发送后自动请求当前消息的首个 HTTP(S) 链接，即使消息只是提及链接。网页正文随当前请求发给配置的模型。用户发送的网址会随会话保存。
- 仅访问标准端口的公开 HTML、XHTML 和纯文本。支持未压缩及 gzip 内容，最多跟随 4 次重定向，总读取超时 15 秒，下载及解压上限各为 2 MiB，正文最多保留 12,000 个字符。
- 工具读取服务器返回的静态内容。登录页、验证码和依赖 JavaScript 渲染的网站可能只返回提示页或部分文字。

## 文件清单

路径从仓库根目录起算。

| 文件 | 变更 |
| --- | --- |
| `backend/agent/tools/read_url.py` | 新增网页读取、文本提取、访问限制和模型上下文构造 |
| `backend/agent/bootstrap.py` | 注册读取工具 |
| `backend/agent/runtime.py` | 按工具选择读取用户指定网址，推送执行状态和来源 |
| `backend/api/conversation.py` | 普通聊天接入网页正文和失败提示 |
| `backend/tests/test_read_url.py` | 新增离线专项测试 |
| `frontend/ai-workspace/src/composables/chat/useChatMode.ts` | 新增 Agent 工具选项 |
| `frontend/ai-workspace/src/composables/chat/useStreamReply.ts` | 显示中文工具名称 |
| `frontend/ai-workspace/src/components/chat/ToolCard.vue` | 展示可点击的来源和截断提示 |
| `frontend/ai-workspace/src/components/chat/WebSearchSources.spec.ts` | 追加网页来源卡片测试 |
| `frontend/note/url-reading-acceptance.md` | 本报告 |

## 复验

在 backend 目录执行 `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_read_url.py` 可复跑网页专项测试。将末尾路径改为 `tests` 可运行后端全套测试。在 frontend/ai-workspace 目录分别执行 `pnpm exec vitest run` 和 `pnpm build` 可复验前端。
