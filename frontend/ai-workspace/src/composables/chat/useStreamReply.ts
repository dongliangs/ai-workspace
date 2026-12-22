import { nextTick, reactive, ref } from 'vue'
import type { Ref } from 'vue'
import {
  resumeAgentMessageStream,
  resumeChatMessageStream,
  sendMessageStream,
  sendAgentMessageStream,
} from '@/api/conversation'
import {
  resumeKnowledgeMessageStream,
  sendKnowledgeMessageStream,
} from '@/api/knowledgeChat'
import {
  cancelGeneration,
  getGeneration,
  type GenerationSnapshot,
} from '@/api/generation'
import { StreamError } from '@/utils/request'
import { createTtftTracker, type TtftTracker } from '@/utils/telemetry'
import { trackEvent } from '@/utils/observability'
import {
  clearPendingGeneration,
  listPendingGenerations,
  loadPendingGeneration,
  markPendingCancellation,
  savePendingGeneration,
  updatePendingConversation,
  updatePendingProgress,
} from '@/utils/generationRecovery'
import type { ChatMessage } from '@/components/chat/types'
import type { ChatMode } from './useChatMode'

/**
 * 流式渲染批处理器（基于 requestAnimationFrame）。
 * ---------------------------------------------------------------------------
 * 为什么需要它：
 *   SSE 流通常每几十毫秒推送一个 token。若每个 token 都直接执行
 *   `msg.content += ...` 并调用 scrollToBottom()，同一帧内会触发多次响应式
 *   更新、Markdown 重渲染与滚动布局计算，主线程容易掉帧。
 *
 * 工作方式：
 *   - append(text)：把增量放进缓冲，只在下一帧真正写入响应式 content；
 *   - requestScroll()：工具事件等非文本更新只预约一次下一帧滚动；
 *   - flush()：流结束 / 被打断时同步提交剩余缓冲，保证最后一个 token
 *     不会被丢掉，同时只做一次最终滚动。
 *
 * @param apply  把一批文本增量写入目标消息（通常是 content += text）
 * @param scroll 滚动到底部的函数（内部已用 nextTick，确保 DOM 已更新）
 */
function createStreamBatcher(
  apply: (text: string) => void,
  scroll: () => void,
) {
  /** 当前帧尚未提交的文本增量 */
  let buffer = ''
  /** 已预约的 rAF id，null 表示当前没有待执行帧 */
  let frameId: number | null = null
  /** 本帧是否还需要滚动（文本追加或工具事件都会置为 true） */
  let scrollPending = false

  /** 帧回调：一次性提交文本 + 滚动，然后清空待办标记 */
  const commit = () => {
    frameId = null
    if (buffer) {
      const text = buffer
      buffer = ''
      apply(text)
    }
    if (scrollPending) {
      scrollPending = false
      scroll()
    }
  }

  /** 预约下一帧；同一帧内重复调用只保留一个 rAF */
  const schedule = () => {
    if (frameId !== null) return
    frameId = requestAnimationFrame(commit)
  }

  return {
    /** 追加文本增量（同一帧内多次追加会合并为一次 content 更新） */
    append(text: string) {
      if (!text) return
      buffer += text
      // 有新文本必然需要跟随滚动，和文本一起在同一帧提交
      scrollPending = true
      schedule()
    },
    /** 只请求滚动（工具开始/结束、检索结果等非文本事件） */
    requestScroll() {
      scrollPending = true
      schedule()
    },
    /** 立即提交所有缓冲并滚动（流结束、异常、用户中断时调用） */
    flush() {
      if (frameId !== null) {
        cancelAnimationFrame(frameId)
        frameId = null
      }
      scrollPending = true
      commit()
    },
  }
}

interface ActiveStreamRequest {
  id: number
  controller: AbortController
  message: ChatMessage
  conversationId: number | null
  generationId: string | null
  eventOffset: number
  stopIntent: 'user' | 'dispose' | null
  cancelStarted: boolean
  cancelConfirmed: boolean
}

export type GenerationRecoveryStatus =
  | GenerationSnapshot['status']
  | 'missing'
  | 'cancelling'
  | 'unavailable'

export interface GenerationRecoveryResult {
  status: GenerationRecoveryStatus
  conversationId: number | null
  /** 终态任务没有在当前页面重放，调用方应重新加载持久化历史。 */
  needsHistoryReload: boolean
}

interface StreamOperationOptions {
  resumeGenerationId?: string
  resumeOffset?: number
}

/**
 * 流式回复：普通 Chat / Agent / 知识库问答三条链路，统一管理 loading / 中断状态，
 * 以及断网 / 流中断 / 超时 / HTTP 错误的异常收尾。
 */
export function useStreamReply(opts: {
  messages: Ref<ChatMessage[]>
  uid: () => number
  now: () => string
  scrollToBottom: () => void
  /** 当前视图模式（决定调用哪条流式接口） */
  mode: ChatMode
  selectedTools: Ref<string[]>
  /** 知识库问答：当前检索范围（knowledge 视图提供，其余模式返回 null） */
  knowledgeBaseId?: () => number | null
  /** 知识库问答：后端在首次提问时创建会话，通过 done 事件回传 id */
  onKnowledgeConversation?: (id: number) => void
  /** Agent 模式：当前绑定的知识库 id（Agent 视图提供，随消息发送供 knowledge_search 检索） */
  agentKnowledgeBaseId?: () => number | null
  /** 普通 Chat / Agent 新建会话时，后端一体化接口回传的会话 id */
  onConversationCreated?: (id: number) => void
  /** 当前是否绑定知识库（用于 TTFT 分维度上报） */
  isKnowledgeBound?: () => boolean
  /** 恢复运行中任务前先加载会话历史，补回已持久化的用户消息。 */
  onBeforeRecovery?: (conversationId: number) => Promise<void>
}) {
  const {
    messages,
    uid,
    now,
    scrollToBottom,
    mode,
    selectedTools,
    knowledgeBaseId,
    onKnowledgeConversation,
    agentKnowledgeBaseId,
    onConversationCreated,
    isKnowledgeBound,
    onBeforeRecovery,
  } = opts

  /** 是否走 Agent 链路（仅 agent 模式；知识库问答走独立 RAG 端点） */
  const isAgentMode = mode === 'agent'

  const loading = ref(false)
  let nextRequestId = 1
  let activeRequest: ActiveStreamRequest | null = null
  let recoveryEpoch = 0

  function isRequestOwner(request: ActiveStreamRequest): boolean {
    return activeRequest?.id === request.id
  }

  function isRequestActive(request: ActiveStreamRequest): boolean {
    return isRequestOwner(request) && !request.controller.signal.aborted
  }

  function bindGenerationId(request: ActiveStreamRequest, generationId: string) {
    if (!isRequestOwner(request) || request.generationId === generationId) return
    request.generationId = generationId
    request.message.generationId = generationId
    savePendingGeneration({
      generationId,
      conversationId: request.conversationId,
      mode,
      startedAt: Date.now(),
      eventOffset: request.eventOffset,
    })
  }

  function bindConversationId(request: ActiveStreamRequest, conversationId: number) {
    request.conversationId = conversationId
    if (request.generationId) {
      updatePendingConversation(mode, request.generationId, conversationId)
    }
  }

  function generationCallbacks(request: ActiveStreamRequest) {
    return {
      onGenerationId: (id: string) => bindGenerationId(request, id),
      onResponse: (response: Response) => {
        const id = response.headers.get('X-Generation-ID')
        if (id) bindGenerationId(request, id)
      },
      onFrame: () => {
        request.eventOffset += 1
      },
    }
  }

  /** 停止当前流式生成（输入栏停止按钮回调） */
  function stop() {
    const request = activeRequest
    if (!request) return
    request.stopIntent = 'user'
    if (request.generationId && !request.cancelStarted) {
      request.cancelStarted = true
      markPendingCancellation(mode, request.generationId)
      // 先显式通知服务端取消。仅 abort fetch 现在只会解除消费者，
      // 后台任务会继续运行，因此不能再把断连等同于用户主动停止。
      void cancelGeneration(request.generationId)
        .then(() => {
          request.cancelConfirmed = true
          clearPendingGeneration(mode, request.generationId ?? undefined)
        })
        .catch((err) => {
          if (isNotFoundError(err)) {
            request.cancelConfirmed = true
            clearPendingGeneration(mode, request.generationId ?? undefined)
            return
          }
          if (request.generationId) {
            updatePendingProgress(
              mode,
              request.generationId,
              request.eventOffset,
            )
          }
          request.message.error = '停止请求未送达，联网后将自动重试取消'
          request.message.errorRetryable = false
          trackEvent(
            'stream_cancel_error',
            {
              mode,
              conversation_id: request.conversationId,
              error_message: streamErrorMessage(err),
            },
            { level: 'warn' },
          )
        })
    }
    request.controller.abort()
  }

  /** 页面卸载/会话切换时调用：不弹提示，直接断开当前流。 */
  function dispose() {
    recoveryEpoch += 1
    if (!activeRequest) return
    // 用户已经请求停止时，页面切换不能把该意图覆盖成普通消费者断连。
    if (activeRequest.stopIntent !== 'user') {
      activeRequest.stopIntent = 'dispose'
    }
    activeRequest.controller.abort()
  }

  /**
   * 流式回复：根据模式分流到普通 Chat / Agent / 知识库问答。
   * conversationId 为 null 仅允许出现在知识库问答首次提问（由后端创建会话）。
   */
  async function runReply(
    conversationId: number | null,
    userText: string,
    fileIds: number[] = [],
  ) {
    await startReply(conversationId, userText, fileIds)
  }

  /**
   * 统一启动普通发送和断线续传。
   * 续传复用同一套三模式状态机，避免恢复逻辑另写一份消息追加代码。
   */
  async function startReply(
    conversationId: number | null,
    userText: string,
    fileIds: number[],
    operation: StreamOperationOptions = {},
  ) {
    if (activeRequest) return

    loading.value = true

    const resumeGenerationId = operation.resumeGenerationId ?? null
    const resumeOffset = Math.max(0, Math.floor(operation.resumeOffset ?? 0))
    const existingMessage = resumeGenerationId
      ? messages.value.find(
        (message) =>
          message.role === 'assistant' &&
          message.generationId === resumeGenerationId,
      )
      : undefined

    let placeholder: ChatMessage
    if (existingMessage) {
      placeholder = existingMessage
      placeholder.pending = true
      placeholder.error = undefined
      placeholder.errorRetryable = undefined
      if (resumeOffset === 0) {
        placeholder.content = ''
        placeholder.sources = undefined
        if (mode === 'agent') {
          placeholder.steps = []
          placeholder.tools = []
        }
      }
      if (mode === 'knowledge') placeholder.retrieving = true
    } else {
      // 流回调和消息列表必须共用 Vue 代理，写原始对象不会触发增量渲染。
      placeholder = reactive<ChatMessage>({
        id: uid(),
        role: 'assistant',
        content: '',
        time: now(),
        pending: true,
        generationId: resumeGenerationId ?? undefined,
        // Agent 模式预初始化 steps/tools 数组
        ...(mode === 'agent' ? { steps: [], tools: [] } : {}),
        // 知识库问答：进入检索阶段
        ...(mode === 'knowledge' ? { retrieving: true } : {}),
      })
      messages.value.push(placeholder)
    }
    scrollToBottom()

    const request: ActiveStreamRequest = {
      id: nextRequestId++,
      controller: new AbortController(),
      message: placeholder,
      conversationId,
      generationId: resumeGenerationId,
      eventOffset: resumeOffset,
      stopIntent: null,
      cancelStarted: false,
      cancelConfirmed: false,
    }
    activeRequest = request

    /**
     * TTFT 计时器：从 runReply 进入（用户提交后的第一个异步点）开始计时。
     * conversationId 为空说明本次是首条消息，后端会一体化创建会话，
     * isNewConversation 维度用于对比“建会话 + 首字”与普通追加消息的差异。
     */
    const tracker = createTtftTracker({
      mode,
      is_resume: Boolean(resumeGenerationId),
      isNewConversation: conversationId == null && !resumeGenerationId,
      isKnowledgeBound: mode === 'knowledge' || Boolean(isKnowledgeBound?.() ?? agentKnowledgeBaseId?.()),
    })
    trackEvent(
      resumeGenerationId ? 'stream_resume' : 'stream_start',
      {
        mode,
        is_new_conversation: conversationId == null,
        is_knowledge_bound: roleHasKnowledgeBase(),
        file_count: fileIds.length,
        is_recovery: Boolean(resumeGenerationId),
        resume_offset: resumeGenerationId ? resumeOffset : null,
      },
      { traceId: tracker.getTraceId() },
    )

    try {
      if (mode === 'knowledge') {
        await runKnowledgeReply(request, userText, tracker, operation)
      } else if (isAgentMode) {
        await runAgentReply(request, userText, fileIds, tracker, operation)
      } else {
        // 普通 Chat：conversationId 允许为 null，由 /conversations/messages 一体化接口创建会话
        await runChatReply(request, userText, fileIds, tracker, operation)
      }
    } finally {
      if (isRequestOwner(request)) {
        activeRequest = null
        loading.value = false
      }
    }
  }

  /**
   * 查询最近一次未完成生成并按状态恢复。
   * - running：从事件流回放并继续订阅；
   * - completed/cancelled/error：清理本地恢复记录，由页面加载持久化历史；
   * - missing：任务已过期或不属于当前用户；
   * - unavailable：查询失败，保留记录等待下次联网重试。
   */
  async function recoverPendingGeneration(options: {
    conversationId?: number | null
    skipCancellationRetry?: boolean
  } = {}): Promise<GenerationRecoveryResult | null> {
    if (activeRequest) return null

    const epoch = ++recoveryEpoch
    const pending = loadPendingGeneration(mode, options.conversationId)
    if (!pending) return null

    // 用户此前已点击停止，但取消请求没有送达。重连后只重试取消，
    // 不能把该任务当成普通断线继续恢复生成。
    if (pending.cancelRequestedAt) {
      if (options.skipCancellationRetry) {
        return {
          status: 'cancelling',
          conversationId: pending.conversationId,
          needsHistoryReload: pending.conversationId != null,
        }
      }
      try {
        await cancelGeneration(pending.generationId)
        clearPendingGeneration(mode, pending.generationId)
        return {
          status: 'cancelled',
          conversationId: pending.conversationId,
          needsHistoryReload: pending.conversationId != null,
        }
      } catch (err) {
        if (isNotFoundError(err)) {
          clearPendingGeneration(mode, pending.generationId)
          return {
            status: 'cancelled',
            conversationId: pending.conversationId,
            needsHistoryReload: pending.conversationId != null,
          }
        }
        return {
          status: 'cancelling',
          conversationId: pending.conversationId,
          needsHistoryReload: pending.conversationId != null,
        }
      }
    }

    let snapshot: GenerationSnapshot
    try {
      snapshot = await getGeneration(pending.generationId)
    } catch (err) {
      if (isNotFoundError(err)) {
        clearPendingGeneration(mode, pending.generationId)
        return {
          status: 'missing',
          conversationId: pending.conversationId,
          needsHistoryReload: false,
        }
      }
      return {
        status: 'unavailable',
        conversationId: pending.conversationId,
        needsHistoryReload: false,
      }
    }
    if (epoch !== recoveryEpoch) return null

    const conversationId = snapshot.conversation_id || pending.conversationId
    if (snapshot.status !== 'running') {
      clearPendingGeneration(mode, pending.generationId)
      return {
        status: snapshot.status,
        conversationId,
        needsHistoryReload: conversationId != null,
      }
    }

    const existingMessage = messages.value.some(
      (message) =>
        message.role === 'assistant' &&
        message.generationId === pending.generationId,
    )

    // 刷新后的新页面没有旧消息，从 0 回放以同时恢复 Agent 工具事件和知识库来源；
    // 同一页面网络恢复则从已消费位置继续，避免重复追加已经显示的正文。
    const resumeOffset = existingMessage
      ? Math.min(pending.eventOffset, snapshot.event_count)
      : 0

    if (
      !existingMessage &&
      messages.value.length === 0 &&
      conversationId != null
    ) {
      await onBeforeRecovery?.(conversationId)
    }
    if (epoch !== recoveryEpoch) return null

    await startReply(conversationId, '', [], {
      resumeGenerationId: pending.generationId,
      resumeOffset,
    })

    return {
      status: 'running',
      conversationId,
      needsHistoryReload: false,
    }
  }

  /**
   * 重试所有“用户已停止但接口未确认”的任务。
   * 不依赖当前选中的会话，避免用户切换会话后取消请求一直悬空。
   */
  async function retryPendingCancellations(): Promise<{
    attempted: number
    failed: number
  }> {
    const pending = listPendingGenerations(mode).filter(
      (record) => record.cancelRequestedAt,
    )
    let failed = 0

    for (const record of pending) {
      try {
        await cancelGeneration(record.generationId)
        clearPendingGeneration(mode, record.generationId)
        const message = messages.value.find(
          (item) => item.generationId === record.generationId,
        )
        if (message?.errorRetryable === false) {
          message.error = undefined
          message.errorRetryable = undefined
        }
        trackEvent('stream_cancel_retry', {
          mode,
          generation_id: record.generationId,
          status: 'success',
        })
      } catch (err) {
        if (isNotFoundError(err)) {
          clearPendingGeneration(mode, record.generationId)
          continue
        }
        failed += 1
        trackEvent(
          'stream_cancel_retry',
          {
            mode,
            generation_id: record.generationId,
            status: 'error',
            error_message: streamErrorMessage(err),
          },
          { level: 'warn' },
        )
      }
    }

    return { attempted: pending.length, failed }
  }

  function roleHasKnowledgeBase(): boolean {
    return mode === 'knowledge' || Boolean(isKnowledgeBound?.() ?? agentKnowledgeBaseId?.())
  }

  /**
   * 把异常翻译成 TTFT 上报里的错误类型维度。
   * 用户主动停止单独标记 user_stopped，避免拉高错误率统计。
   */
  function finishStream(
    request: ActiveStreamRequest,
    tracker: TtftTracker,
    options: {
      errorCode?: string | null
      userStopped?: boolean
      detached?: boolean
      preserveRecovery?: boolean
      errorMessage?: string | null
    } = {},
  ) {
    tracker.finish({
      generationId: request.generationId,
      errorCode: options.errorCode,
      userStopped: options.userStopped,
    })
    if (request.generationId) {
      if (options.preserveRecovery) {
        updatePendingProgress(
          mode,
          request.generationId,
          request.eventOffset,
        )
      } else {
        clearPendingGeneration(mode, request.generationId)
      }
    }
    const status = options.userStopped
      ? 'stream_stop'
      : options.detached
        ? 'stream_detach'
      : options.errorCode
        ? 'stream_error'
        : 'stream_complete'
    const hasError = Boolean(
      options.errorCode && !options.userStopped && !options.detached,
    )
    trackEvent(
      status,
      {
        mode,
        conversation_id: request.conversationId,
        is_new_conversation: request.conversationId == null,
        error_code: options.errorCode ?? null,
        error_message: options.errorMessage ?? null,
        recoverable: Boolean(options.preserveRecovery),
      },
      {
        level: hasError ? 'error' : 'info',
        traceId: tracker.getTraceId(),
      },
    )
  }

  function finishTrackerWithError(
    request: ActiveStreamRequest,
    tracker: TtftTracker,
    err: unknown,
  ) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      finishAbortedRequest(request, tracker)
    } else if (err instanceof StreamError) {
      finishStream(request, tracker, {
        errorCode: err.code,
        errorMessage: streamErrorMessage(err),
        preserveRecovery: Boolean(request.generationId),
      })
    } else {
      finishStream(request, tracker, {
        errorCode: 'business',
        errorMessage: streamErrorMessage(err),
      })
    }
  }

  function finishAbortedRequest(
    request: ActiveStreamRequest,
    tracker: TtftTracker,
  ) {
    const userStopped = request.stopIntent === 'user'
    finishStream(request, tracker, {
      errorCode: 'aborted',
      userStopped,
      detached: request.stopIntent === 'dispose',
      // 取消接口尚未确认时不能删除记录；成功回调会随后主动清理。
      preserveRecovery: userStopped ? !request.cancelConfirmed : true,
    })
  }

  /**
   * 流式异常 → 用户可读文案。
   * StreamError（断网/流中断/超时/HTTP错误）自带针对性 message；
   * 其他未知异常统一兜底，避免把技术性错误信息直接抛给用户。
   */
  function streamErrorMessage(err: unknown): string {
    return err instanceof StreamError ? err.message : '请求失败，请重试'
  }

  function isNotFoundError(err: unknown): boolean {
    if (typeof err !== 'object' || err == null || !('response' in err)) return false
    const response = (err as { response?: { status?: number } }).response
    return response?.status === 404
  }

  /** Agent 消息收尾：运行中的步骤标记 done、工具卡片标记指定终态（success/stopped） */
  function finalizeAgentMessage(msg: ChatMessage, toolStatus: 'success' | 'stopped') {
    if (msg.steps) {
      msg.steps.forEach((s) => {
        if (s.status === 'running') s.status = 'done'
      })
    }
    if (msg.tools) {
      msg.tools.forEach((t) => {
        if (t.status === 'running') t.status = toolStatus
      })
    }
  }

  /** 普通 Chat 流式回复 */
  async function runChatReply(
    request: ActiveStreamRequest,
    userText: string,
    fileIds: number[],
    tracker: TtftTracker,
    operation: StreamOperationOptions = {},
  ) {
    // 首个正文写入后只调度一次 nextTick，用于记录“首字完成渲染”的时间点
    let renderScheduled = false

    // 普通 Chat 只有文本增量：rAF 批处理把一帧内的多个 token 合并为一次写入。
    const batcher = createStreamBatcher(
      (text) => {
        if (!isRequestOwner(request)) return
        request.message.content += text
        if (!renderScheduled && text.trim()) {
          renderScheduled = true
          // nextTick 在 Vue 完成 DOM patch 后执行，作为首次渲染完成的代理指标
          nextTick(() => {
            if (isRequestOwner(request)) tracker.markFirstRender()
          })
        }
      },
      () => {
        if (isRequestActive(request)) scrollToBottom()
      },
    )

    const streamOptions = {
      ...generationCallbacks(request),
      signal: request.controller.signal,
      fileIds,
      // TTFT 时间点：fetch 发出 / 响应头到达
      onFetchStart: () => tracker.markFetchStart(),
      onHeaders: () => tracker.markHeaders(),
      // 一体化接口会通过 start 事件回传新建会话 id 与模型名
      onConversationId: (id: number) => {
        if (!isRequestActive(request)) return
        bindConversationId(request, id)
        tracker.setConversationId(id)
        onConversationCreated?.(id)
      },
      onModel: (model: string) => tracker.setModel(model),
    }

    try {
      const chunks = operation.resumeGenerationId
        ? resumeChatMessageStream(
          operation.resumeGenerationId,
          operation.resumeOffset ?? 0,
          streamOptions,
        )
        : sendMessageStream(
          request.conversationId,
          userText,
          streamOptions,
        )

      for await (const chunk of chunks) {
        if (!isRequestActive(request)) break
        tracker.countChunk()
        tracker.markFirstEvent()
        if (chunk.content) {
          // 记录首个非空正文到达（尚未渲染），用于拆分 Network/Render TTFT
          if (chunk.content.trim()) tracker.markFirstText()
          batcher.append(chunk.content)
        }
      }
      // 先提交最后一帧缓冲，再结束 pending，避免尾部 token 丢失
      batcher.flush()
      await nextTick()
      // 正常完成和用户停止都必须退出 pending，否则输入区会一直显示生成中。
      request.message.pending = false
      request.message.time = now()
      if (isRequestActive(request)) {
        finishStream(request, tracker)
      } else {
        finishAbortedRequest(request, tracker)
      }
    } catch (err) {
      // 异常/中断同样提交缓冲，让用户看到已经接收到的部分内容
      batcher.flush()
      request.message.pending = false
      request.message.time = now()
      if (err instanceof DOMException && err.name === 'AbortError') {
        // 用户主动中断：保留已接收内容（空内容时模板显示"已停止生成"）
      } else {
        // 断网/流中断/超时/HTTP错误：保留已接收的部分内容，标记错误供错误条展示
        request.message.error = streamErrorMessage(err)
        request.message.errorRetryable = true
      }
      finishTrackerWithError(request, tracker, err)
    }
  }

  /** Agent 流式回复：处理 agent_start / text / tool_start / tool_result / done 事件 */
  async function runAgentReply(
    request: ActiveStreamRequest,
    userText: string,
    fileIds: number[],
    tracker: TtftTracker,
    operation: StreamOperationOptions = {},
  ) {
    const tools = selectedTools.value.length ? selectedTools.value : undefined
    // Agent 绑定的知识库：服务端校验归属后注入 AgentContext（kb_id 对 LLM 不可见）
    // 显式携带当前状态（含 null=解绑），服务端按会话持久化绑定
    const kbId = agentKnowledgeBaseId?.() ?? null
    const toolStartedAt = new Map<string, number[]>()

    // 首个正文写入后记录一次首字渲染完成时间
    let renderScheduled = false

    // Agent 链路同时有文本 token 和工具事件：
    // - 文本走 append 合并写入；
    // - 工具/步骤状态立即更新（保证卡片状态及时），滚动统一预约到下一帧。
    const batcher = createStreamBatcher(
      (text) => {
        if (!isRequestOwner(request)) return
        request.message.content += text
        if (!renderScheduled && text.trim()) {
          renderScheduled = true
          nextTick(() => {
            if (isRequestOwner(request)) tracker.markFirstRender()
          })
        }
      },
      () => {
        if (isRequestActive(request)) scrollToBottom()
      },
    )

    const streamOptions = {
      ...generationCallbacks(request),
      signal: request.controller.signal,
      onFetchStart: () => tracker.markFetchStart(),
      onHeaders: () => tracker.markHeaders(),
    }

    try {
      const events = operation.resumeGenerationId
        ? resumeAgentMessageStream(
          operation.resumeGenerationId,
          operation.resumeOffset ?? 0,
          streamOptions,
        )
        : sendAgentMessageStream(
          request.conversationId,
          userText,
          {
            fileIds: fileIds.length ? fileIds : undefined,
            tools,
            kbId,
            // 新建会话时由一体化接口使用该标题
            title: userText.slice(0, 30),
          },
          streamOptions,
        )

      for await (const evt of events) {
        if (!isRequestActive(request)) break
        tracker.countChunk()
        tracker.markFirstEvent()
        const msg = request.message

        switch (evt.type) {
          case 'agent_start':
            // Agent 开始：补充会话 id（一体化建会话）与模型名，并添加"理解任务"步骤
            if (evt.conversation_id) {
              bindConversationId(request, evt.conversation_id)
              tracker.setConversationId(evt.conversation_id)
              onConversationCreated?.(evt.conversation_id)
            }
            tracker.setModel(evt.model)
            if (msg.steps) {
              msg.steps.push({ id: uid(), label: '思考任务', status: 'running' })
            }
            break

          case 'text':
            // 文本增量进入缓冲区，由 rAF 回调统一追加，减少 Markdown 重渲染次数
            if (evt.content.trim()) tracker.markFirstText()
            batcher.append(evt.content)
            break

          case 'tool_start': {
            const starts = toolStartedAt.get(evt.tool) ?? []
            starts.push(performance.now())
            toolStartedAt.set(evt.tool, starts)
            trackEvent('tool_start', { mode, tool: evt.tool })
            // 把上一个 running 步骤标记为 done
            if (msg.steps && msg.steps.length) {
              const lastRunning = [...msg.steps].reverse().find((s) => s.status === 'running')
              if (lastRunning) lastRunning.status = 'done'
            }
            // 添加工具调用步骤
            if (msg.steps) {
              msg.steps.push({
                id: uid(),
                label: toolLabel(evt.tool),
                status: 'running',
              })
            }
            // 添加工具卡片
            if (msg.tools) {
              msg.tools.push({
                id: uid(),
                tool: evt.tool,
                status: 'running',
                arguments: evt.arguments,
              })
            }
            break
          }

          case 'tool_result': {
            const startedAt = toolStartedAt.get(evt.tool)?.shift()
            trackEvent(
              'tool_result',
              {
                mode,
                tool: evt.tool,
                status: evt.status,
                duration_ms:
                  startedAt == null ? null : Math.round(performance.now() - startedAt),
              },
              { level: evt.status === 'error' ? 'warn' : 'info' },
            )
            // 更新对应工具卡片状态（按 tool 名匹配最后一个 running 的）
            if (msg.tools) {
              const target = [...msg.tools]
                .reverse()
                .find((t) => t.tool === evt.tool && t.status === 'running')
              if (target) {
                target.status = evt.status
                target.result = evt.result
              }
            }
            break
          }

          case 'done':
            // 标记所有 running 步骤为 done
            if (msg.steps) {
              msg.steps.forEach((s) => {
                if (s.status === 'running') s.status = 'done'
              })
            }
            msg.pending = false
            msg.time = now()
            if (evt.message_id) msg.id = evt.message_id
            break
        }
        // 所有事件只预约一次下一帧滚动，避免同一帧内出现多次 scrollTop 赋值
        batcher.requestScroll()
      }

      // 流结束：提交最后一批文本缓冲
      batcher.flush()
      await nextTick()

      // 流结束但没收到 done 事件：收尾
      if (isRequestActive(request)) {
        const msg = request.message
        msg.pending = false
        msg.time = now()
        finalizeAgentMessage(msg, 'success')
        finishStream(request, tracker)
      } else {
        finishAbortedRequest(request, tracker)
      }
    } catch (err) {
      // 异常/中断：先落盘已接收内容，再把运行中的步骤和工具卡片收尾
      batcher.flush()
      const msg = request.message
      msg.pending = false
      msg.time = now()
      // 中断/异常都要把运行中的步骤与工具收尾，避免卡片一直转圈
      finalizeAgentMessage(msg, 'stopped')
      if (err instanceof DOMException && err.name === 'AbortError') {
        // 用户主动中断：保留已接收内容
      } else {
        // 断网/流中断/超时/HTTP错误：保留已接收内容，标记错误供错误条展示
        msg.error = streamErrorMessage(err)
        msg.errorRetryable = true
      }
      finishTrackerWithError(request, tracker, err)
    }
  }

  /**
   * 知识库问答流式回复：
   * start → retrieval_start → retrieval_result → text(多次) → done
   */
  async function runKnowledgeReply(
    request: ActiveStreamRequest,
    question: string,
    tracker: TtftTracker,
    operation: StreamOperationOptions = {},
  ) {
    const kbId = knowledgeBaseId?.() ?? null
    if (kbId == null && !operation.resumeGenerationId) {
      const msg = request.message
      msg.pending = false
      msg.retrieving = false
      msg.error = '未选择知识库，无法进行问答'
      // 前置校验失败，也上报一次失败维度，便于统计“配置缺失”类错误
      finishStream(request, tracker, {
        errorCode: 'config',
        errorMessage: msg.error,
      })
      return
    }

    // 首个正文写入后记录一次首字渲染完成时间
    let renderScheduled = false
    // 后端业务错误帧（检索失败/AI 服务失败）不抛异常，需要手动记入错误维度
    let businessError: string | null = null
    let retrievalStartedAt: number | null = null

    // 知识库问答同样按帧合并文本；检索阶段的状态变化只预约滚动。
    const batcher = createStreamBatcher(
      (text) => {
        if (!isRequestOwner(request)) return
        request.message.content += text
        if (!renderScheduled && text.trim()) {
          renderScheduled = true
          nextTick(() => {
            if (isRequestOwner(request)) tracker.markFirstRender()
          })
        }
      },
      () => {
        if (isRequestActive(request)) scrollToBottom()
      },
    )

    const streamOptions = {
      ...generationCallbacks(request),
      signal: request.controller.signal,
      onFetchStart: () => tracker.markFetchStart(),
      onHeaders: () => tracker.markHeaders(),
      onConversationId: (id: number) => {
        if (!isRequestActive(request)) return
        bindConversationId(request, id)
        tracker.setConversationId(id)
        onKnowledgeConversation?.(id)
      },
      onModel: (model: string) => tracker.setModel(model),
    }

    try {
      const events = operation.resumeGenerationId
        ? resumeKnowledgeMessageStream(
          operation.resumeGenerationId,
          operation.resumeOffset ?? 0,
          streamOptions,
        )
        : sendKnowledgeMessageStream(
          kbId as number,
          question,
          request.conversationId,
          streamOptions,
        )

      for await (const evt of events) {
        if (!isRequestActive(request)) break
        tracker.countChunk()
        tracker.markFirstEvent()
        const msg = request.message

        switch (evt.type) {
          case 'start':
            // API 层已优先回调；这里兜底直接消费事件的调用方，保持元数据一致。
            tracker.setModel(evt.model)
            break

          case 'retrieval_start':
            msg.retrieving = true
            retrievalStartedAt = performance.now()
            break

          case 'retrieval_result':
            // 检索完成：记录来源（可能为空，表示知识库中没有相关资料）
            msg.retrieving = false
            msg.sources = evt.sources
            trackEvent('retrieval_result', {
              mode,
              source_count: evt.sources?.length ?? 0,
              duration_ms:
                retrievalStartedAt == null
                  ? null
                  : Math.round(performance.now() - retrievalStartedAt),
            })
            break

          case 'text':
            // 首个增量到达，结束检索态；文本进入 rAF 缓冲合并渲染
            msg.retrieving = false
            if (evt.content.trim()) tracker.markFirstText()
            batcher.append(evt.content)
            break

          case 'done':
            msg.pending = false
            msg.retrieving = false
            msg.time = now()
            if (evt.messageId) msg.id = evt.messageId
            // 首次提问由后端创建会话：回传 id 供后续消息复用
            if (evt.conversationId) {
              bindConversationId(request, evt.conversationId)
              onKnowledgeConversation?.(evt.conversationId)
            }
            // done 的 sources 只有 4 个字段（无 chunk_index/score），
            // 仅在 retrieval_result 没拿到来源时兜底，避免覆盖更完整的来源信息
            if (!msg.sources?.length && evt.sources?.length) msg.sources = evt.sources
            break

          case 'error':
            // 后端业务级错误（检索失败/AI 服务失败）：保留已有内容并展示错误条
            msg.error = evt.message
            businessError = 'business'
            break
        }
        // 检索结果、错误等事件只触发下一帧的一次滚动
        batcher.requestScroll()
      }

      // 流结束：提交最后一批文本缓冲
      batcher.flush()
      await nextTick()

      // 流结束：收尾（正常 done 已在事件里处理，这里兜底未收到 done 的情况）
      const msg = request.message
      msg.pending = false
      msg.retrieving = false
      if (!msg.error) msg.time = now()
      if (!isRequestActive(request)) {
        finishAbortedRequest(request, tracker)
      } else {
        finishStream(request, tracker, {
          errorCode: businessError,
          errorMessage: msg.error,
        })
      }
    } catch (err) {
      // 异常/中断：先落盘已接收内容
      batcher.flush()
      const msg = request.message
      msg.pending = false
      msg.retrieving = false
      msg.time = now()
      if (err instanceof DOMException && err.name === 'AbortError') {
        // 用户主动中断：保留已接收内容
      } else {
        // 断网/流中断/超时/HTTP错误：保留已接收内容，标记错误供错误条展示
        msg.error = streamErrorMessage(err)
        msg.errorRetryable = true
      }
      finishTrackerWithError(request, tracker, err)
    }
  }

  /** 工具名 → 中文标签 */
  function toolLabel(tool: string): string {
    const map: Record<string, string> = {
      calculator: '执行计算',
      analyze_excel: '分析 Excel',
      generate_chart: '生成图表',
      knowledge_search: '检索知识库',
      web_search: '联网搜索',
      read_url: '读取网页',
    }
    return map[tool] ?? tool
  }

  return {
    loading,
    stop,
    dispose,
    runReply,
    recoverPendingGeneration,
    retryPendingCancellations,
  }
}
