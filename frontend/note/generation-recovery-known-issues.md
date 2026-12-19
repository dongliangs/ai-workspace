# 断线恢复与任务续传问题记录

记录日期：2026-12-08

## 背景

断线恢复和任务续传主流程已经实现：

- 服务端 SSE 消费者断开后，后台生成器继续运行并缓存事件。
- 前端保存 generation id、conversation id 和事件 offset。
- 页面刷新或网络恢复后可查询任务快照、回放事件并继续订阅。

代码审查发现以下两个边界问题尚未闭环。

## 问题一：用户停止时取消接口失败

现象：

- 用户点击停止后，前端立即 abort 本地流。
- 前端调用取消接口失败时，错误被静默忽略。
- 本地恢复记录仍按“用户主动停止”清理。
- 服务端可能没有收到取消信号，后台继续生成并消耗模型额度。

根因：

- `stop()` 中 `cancelGeneration()` 是 fire-and-forget。
- `finishAbortedRequest()` 将 `stopIntent=user` 直接视为取消成功。
- 恢复记录没有“用户已请求取消但尚未确认”的状态。

修复目标：

- 用户停止后先标记取消意图。
- 取消接口成功或确认任务已终止后才清理恢复记录。
- 取消接口失败时保留 generation id。
- 网络恢复后优先重试取消，不得把该任务当作普通断线继续生成。

## 问题二：同模式并发任务互相覆盖

现象：

- 会话 A 正在生成时切换到会话 B 并再次生成。
- 会话 B 的恢复记录覆盖会话 A。
- A 的后台任务仍可能运行，但前端已丢失 generation id。

根因：

- 恢复存储结构为 `Partial<Record<ChatMode, PendingGeneration>>`。
- 每种模式只能保存一个任务。

修复目标：

- 恢复记录改为按 generation id 保存多条。
- 切换会话时优先恢复当前 conversation id 对应的任务。
- 没有会话上下文时选择最近的待恢复任务。
- 其他并行任务记录必须保留，不能因恢复其中一个而删除。

## 验收标准

- 取消接口失败时 pending 记录仍存在，且标记为待取消。
- 重新联网后执行取消重试，不会恢复该生成流。
- 多会话并行生成时两个 generation id 均存在。
- 恢复其中一个任务不会删除另一个任务。
- 类型检查、前端单测、ESLint、oxlint 和生产构建通过。

状态：已修复（2026-12-08）

## 修复实现

### 1. 按 generationId 保存多条恢复记录

`ai-workspace/src/utils/generationRecovery.ts` 已从
`Partial<Record<ChatMode, PendingGeneration>>` 改为以 generationId 为 key 的
`RecoveryMap`，存储键升级为 `aws_generation_recovery_v2`。

- 同一模式、同一窗口可以保留多个并行任务。
- 每条记录保存 `generationId`、`conversationId`、`mode`、`startedAt`、
  `eventOffset` 和 `cancelRequestedAt`。
- 最多保留 20 条、30 分钟内有效的记录，避免 `sessionStorage` 无上限增长。
- 自动迁移旧 `aws_generation_recovery_v1` 数据，迁移后删除旧键。
- `listPendingGenerations()` 支持按模式和 `conversationId` 精确筛选；
  恢复其中一个任务时只清理对应 generationId，不会误删并行任务。

### 2. 停止改为“待确认取消”

`ai-workspace/src/composables/chat/useStreamReply.ts` 调整了用户停止流程：

- 点击停止后先写入 `cancelRequestedAt`，再调用服务端取消接口并 abort
  本地消费者。
- 只有取消接口成功，或服务端明确返回任务不存在，才清理恢复记录。
- 取消接口失败时保留 generationId，并显示
  “停止请求未送达，联网后将自动重试取消”。
- 该状态禁止普通“重新生成”，避免后台旧任务和新任务同时消耗资源。
- `dispose()` 只处理页面卸载或会话切换，不会覆盖已有的用户停止意图。
- `retryPendingCancellations()` 会批量处理待取消任务；成功记录清理，
  失败记录继续保留，等待下一次联网。
- `recoverPendingGeneration()` 遇到待取消任务时只重试取消，不会把任务
  当作普通断线继续恢复回答。

### 3. 会话级恢复与组件生命周期

`ai-workspace/src/components/chat/ChatWorkspace.vue` 增加了会话选择顺序、
恢复互斥和卸载保护：

- 优先恢复当前 `conversationId` 对应的任务；没有匹配项时才使用最近的
  待恢复任务。
- 网络恢复时先批量重试取消，再恢复普通任务。
- 普通会话和知识库会话切换后，先加载历史，再尝试恢复该会话任务。
- 恢复期间阻止发送和重复恢复，避免同一页面竞态。
- 组件在恢复查询返回后已经卸载时立即退出，不再消费 `pendingPrompt`
  或加载已卸载页面的历史。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| `pnpm type-check` | 通过 |
| `pnpm exec vitest run` | 6 个测试文件、48 个用例通过 |
| `pnpm exec eslint . --quiet` | 通过，0 error |
| `pnpm exec oxlint src` | 通过 |
| `pnpm build-only` | 通过，4141 个模块完成生产构建 |
| `backend/.venv310 ... pytest test_generation_cancel.py test_generation_resume.py` | 通过，10 个用例通过 |

本次新增或扩展的测试覆盖：

- 取消接口失败时恢复记录仍存在，并保持待取消状态。
- 重新联网后重试取消而不是恢复回答。
- 批量取消成功、部分失败和失败记录保留。
- 同一模式多个 generation 并存，恢复其中一个不影响另一个。
- 按会话恢复、旧 v1 存储迁移、过期清理和 generationId 防误删。
