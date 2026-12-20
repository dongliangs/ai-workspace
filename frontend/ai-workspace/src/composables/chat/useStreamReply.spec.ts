import { createApp, h, nextTick, ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '@/components/chat/types'

const mocks = vi.hoisted(() => ({
  sendMessageStream: vi.fn(),
  sendAgentMessageStream: vi.fn(),
  sendKnowledgeMessageStream: vi.fn(),
  resumeChatMessageStream: vi.fn(),
  resumeAgentMessageStream: vi.fn(),
  resumeKnowledgeMessageStream: vi.fn(),
  getGeneration: vi.fn(),
  cancelGeneration: vi.fn(),
  trackEvent: vi.fn(),
  tracker: {
    getTraceId: vi.fn(() => 'trace-test'),
    markFetchStart: vi.fn(),
    markHeaders: vi.fn(),
    markFirstEvent: vi.fn(),
    markFirstText: vi.fn(),
    markFirstRender: vi.fn(),
    setModel: vi.fn(),
    setConversationId: vi.fn(),
    countChunk: vi.fn(),
    finish: vi.fn(),
  },
}))

vi.mock('@/api/conversation', () => ({
  sendMessageStream: mocks.sendMessageStream,
  sendAgentMessageStream: mocks.sendAgentMessageStream,
  resumeChatMessageStream: mocks.resumeChatMessageStream,
  resumeAgentMessageStream: mocks.resumeAgentMessageStream,
}))

vi.mock('@/api/knowledgeChat', () => ({
  sendKnowledgeMessageStream: mocks.sendKnowledgeMessageStream,
  resumeKnowledgeMessageStream: mocks.resumeKnowledgeMessageStream,
}))

vi.mock('@/api/generation', () => ({
  getGeneration: mocks.getGeneration,
  cancelGeneration: mocks.cancelGeneration,
}))

vi.mock('@/utils/telemetry', () => ({
  createTtftTracker: () => mocks.tracker,
}))

vi.mock('@/utils/observability', () => ({
  trackEvent: mocks.trackEvent,
}))

vi.mock('@/utils/request', () => ({
  StreamError: class StreamError extends Error {
    code: string
    received: boolean

    constructor(code: string, message: string, received = false) {
      super(message)
      this.name = 'StreamError'
      this.code = code
      this.received = received
    }
  },
}))

import { useStreamReply } from './useStreamReply'
import { StreamError } from '@/utils/request'
import type { ChatMode } from './useChatMode'
import {
  listPendingGenerations,
  loadPendingGeneration,
  savePendingGeneration,
} from '@/utils/generationRecovery'
import type { GenerationSnapshot } from '@/api/generation'

function createMessages() {
  return ref<ChatMessage[]>([])
}

function createReply(
  messages = createMessages(),
  mode: ChatMode = 'chat',
  overrides: {
    knowledgeBaseId?: () => number | null
    onKnowledgeConversation?: (id: number) => void
    agentKnowledgeBaseId?: () => number | null
    onConversationCreated?: (id: number) => void
    onBeforeRecovery?: (id: number) => Promise<void>
  } = {},
) {
  const selectedTools = ref<string[]>([])
  let nextId = 1
  const reply = useStreamReply({
    messages,
    uid: () => nextId++,
    now: () => '12:00:00',
    scrollToBottom: vi.fn(),
    mode,
    selectedTools,
    onConversationCreated: overrides.onConversationCreated ?? vi.fn(),
    knowledgeBaseId: overrides.knowledgeBaseId,
    onKnowledgeConversation: overrides.onKnowledgeConversation,
    agentKnowledgeBaseId: overrides.agentKnowledgeBaseId,
    onBeforeRecovery: overrides.onBeforeRecovery,
  })
  return { messages, reply }
}

function createDeferred() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

function generationSnapshot(
  overrides: Partial<GenerationSnapshot> = {},
): GenerationSnapshot {
  return {
    generation_id: 'gen-recover',
    conversation_id: 42,
    status: 'running',
    content: '',
    message_id: null,
    event_count: 0,
    cancel_reason: null,
    resumable: true,
    created_at: '2026-12-08T10:00:00Z',
    updated_at: '2026-12-08T10:00:01Z',
    ...overrides,
  }
}

describe('useStreamReply', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    mocks.cancelGeneration.mockResolvedValue({
      generation_id: 'gen-stop',
      conversation_id: 9,
      status: 'cancelled',
    })
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      callback(0)
      return 1
    })
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
  })

  it.each(['chat', 'agent', 'knowledge'] as const)('renders %s while the stream is still open', async (mode) => {
    const messages = createMessages()
    const { reply } = createReply(messages, mode, { knowledgeBaseId: () => 1 })
    const first = createDeferred()
    const release = createDeferred()
    const send = { chat: mocks.sendMessageStream, agent: mocks.sendAgentMessageStream,
      knowledge: mocks.sendKnowledgeMessageStream }[mode]
    send.mockImplementationOnce(async function* () {
      await nextTick()
      yield { type: 'text', content: '首段' }
      first.resolve()
      await release.promise
      yield { type: 'text', content: '尾段' }
    })
    const el = document.createElement('div')
    const app = createApp(() => h('div', messages.value[0]?.content))
    app.mount(el)
    const running = reply.runReply(null, 'test')
    try {
      await first.promise
      await nextTick()
      expect(reply.loading.value).toBe(true)
      expect(el.textContent).toBe('首段')
    } finally {
      release.resolve()
      await running
      app.unmount()
    }
    expect(messages.value[0]?.content).toBe('首段尾段')
  })

  it('streams chat text, records render timing and completes once', async () => {
    mocks.sendMessageStream.mockImplementation(async function* () {
      yield { content: '你' }
      yield { content: '好' }
    })
    const { messages, reply } = createReply()

    await reply.runReply(null, 'hello')
    await nextTick()

    expect(messages.value).toHaveLength(1)
    expect(messages.value[0]).toMatchObject({
      role: 'assistant',
      content: '你好',
      pending: false,
    })
    expect(mocks.tracker.markFirstText).toHaveBeenCalled()
    expect(mocks.tracker.markFirstRender).toHaveBeenCalled()
    expect(mocks.tracker.finish).toHaveBeenCalledTimes(1)
    expect(mocks.trackEvent).toHaveBeenCalledWith(
      'stream_complete',
      expect.objectContaining({ mode: 'chat' }),
      expect.objectContaining({ traceId: 'trace-test' }),
    )
    expect(reply.loading.value).toBe(false)
  })

  it('keeps received content and exposes a classified stream error', async () => {
    mocks.sendMessageStream.mockImplementation(async function* () {
      yield { content: '已经收到' }
      throw new StreamError('stream', '网络中断', true)
    })
    const { messages, reply } = createReply()

    await reply.runReply(7, 'hello')
    await nextTick()

    expect(messages.value[0]).toMatchObject({
      content: '已经收到',
      pending: false,
      error: '网络中断',
    })
    expect(mocks.tracker.finish).toHaveBeenCalledWith({ errorCode: 'stream', generationId: null })
    expect(mocks.trackEvent).toHaveBeenCalledWith(
      'stream_error',
      expect.objectContaining({ error_code: 'stream' }),
      expect.objectContaining({ level: 'error' }),
    )
  })

  it('aborts the active stream when stop is requested', async () => {
    const gate = createDeferred()
    mocks.sendMessageStream.mockImplementation(async function* (
      _conversationId: number | null,
      _content: string,
      options: { onGenerationId?: (id: string) => void },
    ) {
      options.onGenerationId?.('gen-stop')
      yield { content: '部分内容' }
      await gate.promise
      yield { content: '不应写入' }
    })
    const { messages, reply } = createReply()

    const running = reply.runReply(9, 'hello')
    await vi.waitFor(() => expect(messages.value[0]?.content).toBe('部分内容'))
    reply.stop()
    gate.resolve()
    await running

    expect(messages.value[0]).toMatchObject({
      content: '部分内容',
      pending: false,
    })
    expect(messages.value[0]?.error).toBeUndefined()
    expect(mocks.tracker.finish).toHaveBeenCalledWith({
      generationId: 'gen-stop',
      errorCode: 'aborted',
      userStopped: true,
    })
    expect(mocks.cancelGeneration).toHaveBeenCalledWith('gen-stop')
    await vi.waitFor(() => expect(loadPendingGeneration('chat')).toBeNull())
  })

  it('keeps the recovery record when the cancel request fails', async () => {
    mocks.cancelGeneration.mockRejectedValue(
      new StreamError('network', '取消请求网络失败'),
    )
    const gate = createDeferred()
    mocks.sendMessageStream.mockImplementation(async function* (
      _conversationId: number | null,
      _content: string,
      options: { onGenerationId?: (id: string) => void },
    ) {
      options.onGenerationId?.('gen-cancel-failed')
      yield { content: '部分内容' }
      await gate.promise
    })
    const { messages, reply } = createReply()

    const running = reply.runReply(9, 'hello')
    await vi.waitFor(() => expect(messages.value[0]?.content).toBe('部分内容'))
    reply.stop()
    gate.resolve()
    await running

    await vi.waitFor(() => {
      expect(messages.value[0]?.error).toBe(
        '停止请求未送达，联网后将自动重试取消',
      )
      expect(messages.value[0]?.errorRetryable).toBe(false)
    })
    expect(loadPendingGeneration('chat', 9)).toMatchObject({
      generationId: 'gen-cancel-failed',
      cancelRequestedAt: expect.any(Number),
    })
  })

  it('does not write stale chunks into a replaced conversation array', async () => {
    const gate = createDeferred()
    mocks.sendMessageStream.mockImplementation(async function* () {
      yield { content: '旧会话' }
      await gate.promise
      yield { content: '迟到内容' }
    })
    const messages = createMessages()
    const { reply } = createReply(messages)

    const running = reply.runReply(11, 'hello')
    await vi.waitFor(() => expect(messages.value[0]?.content).toBe('旧会话'))
    reply.dispose()
    messages.value = []
    gate.resolve()
    await running

    expect(messages.value).toEqual([])
    expect(reply.loading.value).toBe(false)
  })

  it('ignores a second run while a request is active', async () => {
    const gate = createDeferred()
    mocks.sendMessageStream.mockImplementation(async function* () {
      await gate.promise
      yield { content: '完成' }
    })
    const { reply } = createReply()

    const first = reply.runReply(3, 'first')
    await Promise.resolve()
    await reply.runReply(4, 'second')
    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1)

    gate.resolve()
    await first
  })

  it('moves Agent steps and tools through the complete streaming state machine', async () => {
    mocks.sendAgentMessageStream.mockImplementation(async function* () {
      yield { type: 'agent_start', conversation_id: 42, model: 'test-model' }
      yield { type: 'text', content: '计算' }
      yield { type: 'tool_start', tool: 'calculator', arguments: { expression: '1+1' } }
      yield { type: 'tool_result', tool: 'calculator', status: 'success', result: 2 }
      yield { type: 'text', content: '完成' }
      yield { type: 'done', message_id: 99 }
    })
    const onConversationCreated = vi.fn()
    const { messages, reply } = createReply(createMessages(), 'agent', {
      onConversationCreated,
      agentKnowledgeBaseId: () => 7,
    })

    await reply.runReply(null, '计算 1+1', [3])
    await nextTick()

    const message = messages.value[0]
    expect(message).toMatchObject({
      id: 99,
      content: '计算完成',
      pending: false,
    })
    expect(message?.steps?.every((step) => step.status === 'done')).toBe(true)
    expect(message?.tools).toEqual([
      expect.objectContaining({
        tool: 'calculator',
        status: 'success',
        result: 2,
      }),
    ])
    expect(onConversationCreated).toHaveBeenCalledWith(42)
    expect(mocks.tracker.setConversationId).toHaveBeenCalledWith(42)
    expect(mocks.tracker.setModel).toHaveBeenCalledWith('test-model')
    expect(mocks.sendAgentMessageStream).toHaveBeenCalledWith(
      null,
      '计算 1+1',
      expect.objectContaining({ fileIds: [3], kbId: 7 }),
      expect.any(Object),
    )
    expect(mocks.trackEvent).toHaveBeenCalledWith(
      'tool_start',
      expect.objectContaining({ tool: 'calculator' }),
    )
    expect(mocks.trackEvent).toHaveBeenCalledWith(
      'tool_result',
      expect.objectContaining({ tool: 'calculator', status: 'success' }),
      expect.any(Object),
    )
    expect(mocks.tracker.finish).toHaveBeenCalledTimes(1)
  })

  it('handles knowledge retrieval events and first-conversation creation', async () => {
    mocks.sendKnowledgeMessageStream.mockImplementation(async function* () {
      yield { type: 'start', model: 'rag-model' }
      yield { type: 'retrieval_start', kbId: 8 }
      yield {
        type: 'retrieval_result',
        sources: [
          {
            index: 1,
            document_id: 10,
            filename: 'guide.md',
            page_number: -1,
          },
        ],
      }
      yield { type: 'text', content: '检索答案' }
      yield {
        type: 'done',
        messageId: 100,
        conversationId: 55,
        sources: [],
      }
    })
    const onKnowledgeConversation = vi.fn()
    const { messages, reply } = createReply(createMessages(), 'knowledge', {
      knowledgeBaseId: () => 8,
      onKnowledgeConversation,
    })

    await reply.runReply(null, '问题')
    await nextTick()

    expect(messages.value[0]).toMatchObject({
      id: 100,
      content: '检索答案',
      pending: false,
      retrieving: false,
    })
    expect(messages.value[0]?.sources).toEqual([
      expect.objectContaining({ filename: 'guide.md', document_id: 10 }),
    ])
    expect(onKnowledgeConversation).toHaveBeenCalledWith(55)
    expect(mocks.trackEvent).toHaveBeenCalledWith(
      'retrieval_result',
      expect.objectContaining({ source_count: 1 }),
    )
    expect(mocks.tracker.setModel).toHaveBeenCalledWith('rag-model')
    expect(mocks.tracker.finish).toHaveBeenCalledTimes(1)
  })

  it('binds generation id from response headers and preserves recovery on network errors', async () => {
    mocks.sendMessageStream.mockImplementation(async function* (
      _conversationId: number | null,
      _content: string,
      options: {
        onResponse?: (response: Response) => void
      },
    ) {
      options.onResponse?.({
        headers: new Headers({ 'X-Generation-ID': 'gen-network' }),
      } as Response)
      yield { content: '已收到一半' }
      throw new StreamError('stream', '网络中断', true)
    })
    const { messages, reply } = createReply()

    await reply.runReply(12, 'hello')

    expect(messages.value[0]).toMatchObject({
      generationId: 'gen-network',
      content: '已收到一半',
      error: '网络中断',
    })
    expect(loadPendingGeneration('chat')).toMatchObject({
      generationId: 'gen-network',
      conversationId: 12,
    })
  })

  it('replays a running generation from offset zero on a refreshed page', async () => {
    savePendingGeneration({
      generationId: 'gen-recover',
      conversationId: 42,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 5,
    })
    mocks.getGeneration.mockResolvedValue(
      generationSnapshot({ event_count: 5 }),
    )
    mocks.resumeChatMessageStream.mockImplementation(async function* () {
      yield { content: '恢复的正文' }
    })
    const onBeforeRecovery = vi.fn(async () => undefined)
    const { messages, reply } = createReply(createMessages(), 'chat', {
      onBeforeRecovery,
    })

    const result = await reply.recoverPendingGeneration()

    expect(onBeforeRecovery).toHaveBeenCalledWith(42)
    expect(mocks.resumeChatMessageStream).toHaveBeenCalledWith(
      'gen-recover',
      0,
      expect.any(Object),
    )
    expect(messages.value[0]).toMatchObject({
      generationId: 'gen-recover',
      content: '恢复的正文',
      pending: false,
    })
    expect(result).toMatchObject({
      status: 'running',
      conversationId: 42,
      needsHistoryReload: false,
    })
  })

  it('resumes from the consumed frame offset on the same page', async () => {
    mocks.sendMessageStream.mockImplementation(async function* (
      _conversationId: number | null,
      _content: string,
      options: {
        onGenerationId?: (id: string) => void
        onFrame?: (frame: { data: string }) => void
      },
    ) {
      options.onGenerationId?.('gen-offset')
      options.onFrame?.({ data: '{"type":"start"}' })
      yield { content: '已有' }
      options.onFrame?.({ data: '{"type":"delta","content":"已有"}' })
      throw new StreamError('stream', '网络中断', true)
    })
    mocks.getGeneration.mockResolvedValue(
      generationSnapshot({
        generation_id: 'gen-offset',
        conversation_id: 46,
        event_count: 4,
      }),
    )
    mocks.resumeChatMessageStream.mockImplementation(async function* () {
      yield { content: '续接' }
    })
    const { messages, reply } = createReply()

    await reply.runReply(46, 'hello')
    const result = await reply.recoverPendingGeneration()

    expect(mocks.resumeChatMessageStream).toHaveBeenCalledWith(
      'gen-offset',
      2,
      expect.any(Object),
    )
    expect(messages.value).toHaveLength(1)
    expect(messages.value[0]).toMatchObject({
      content: '已有续接',
      pending: false,
    })
    expect(result?.conversationId).toBe(46)
  })

  it('clears a completed generation and asks the page to reload persisted history', async () => {
    savePendingGeneration({
      generationId: 'gen-done',
      conversationId: 43,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 8,
    })
    mocks.getGeneration.mockResolvedValue(
      generationSnapshot({
        generation_id: 'gen-done',
        conversation_id: 43,
        status: 'completed',
        event_count: 8,
      }),
    )
    const { reply } = createReply()

    const result = await reply.recoverPendingGeneration()

    expect(mocks.resumeChatMessageStream).not.toHaveBeenCalled()
    expect(loadPendingGeneration('chat')).toBeNull()
    expect(result).toMatchObject({
      status: 'completed',
      conversationId: 43,
      needsHistoryReload: true,
    })
  })

  it('replays Agent tool events while recovering a pending generation', async () => {
    savePendingGeneration({
      generationId: 'gen-agent',
      conversationId: 44,
      mode: 'agent',
      startedAt: Date.now(),
      eventOffset: 0,
    })
    mocks.getGeneration.mockResolvedValue(
      generationSnapshot({
        generation_id: 'gen-agent',
        conversation_id: 44,
        event_count: 4,
      }),
    )
    mocks.resumeAgentMessageStream.mockImplementation(async function* () {
      yield { type: 'agent_start', conversation_id: 44, model: 'agent-model' }
      yield { type: 'text', content: '重放' }
      yield { type: 'tool_start', tool: 'calculator', arguments: {} }
      yield {
        type: 'tool_result',
        tool: 'calculator',
        status: 'success',
        result: 2,
      }
      yield { type: 'done', message_id: 101 }
    })
    const { messages, reply } = createReply(createMessages(), 'agent')

    const result = await reply.recoverPendingGeneration()

    expect(result?.conversationId).toBe(44)
    expect(messages.value[0]).toMatchObject({
      id: 101,
      content: '重放',
      generationId: 'gen-agent',
      pending: false,
    })
    expect(messages.value[0]?.tools).toEqual([
      expect.objectContaining({
        tool: 'calculator',
        status: 'success',
        result: 2,
      }),
    ])
  })

  it('resumes knowledge generation even when no KB is present on the current route', async () => {
    savePendingGeneration({
      generationId: 'gen-kb',
      conversationId: 45,
      mode: 'knowledge',
      startedAt: Date.now(),
      eventOffset: 0,
    })
    mocks.getGeneration.mockResolvedValue(
      generationSnapshot({
        generation_id: 'gen-kb',
        conversation_id: 45,
        event_count: 2,
      }),
    )
    mocks.resumeKnowledgeMessageStream.mockImplementation(async function* () {
      yield { type: 'text', content: '知识库恢复' }
      yield {
        type: 'done',
        messageId: 102,
        conversationId: 45,
        sources: [],
      }
    })
    const { messages, reply } = createReply(createMessages(), 'knowledge')

    await reply.recoverPendingGeneration()

    expect(mocks.resumeKnowledgeMessageStream).toHaveBeenCalledWith(
      'gen-kb',
      0,
      expect.any(Object),
    )
    expect(messages.value[0]).toMatchObject({
      id: 102,
      content: '知识库恢复',
      pending: false,
    })
    expect(messages.value[0]?.error).toBeUndefined()
  })

  it('retries cancellation after reconnect instead of resuming the answer', async () => {
    savePendingGeneration({
      generationId: 'gen-retry-cancel',
      conversationId: 46,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 2,
      cancelRequestedAt: Date.now() - 1000,
    })
    const { reply } = createReply()

    const result = await reply.recoverPendingGeneration({
      conversationId: 46,
    })

    expect(mocks.cancelGeneration).toHaveBeenCalledWith('gen-retry-cancel')
    expect(mocks.getGeneration).not.toHaveBeenCalled()
    expect(mocks.resumeChatMessageStream).not.toHaveBeenCalled()
    expect(result).toMatchObject({
      status: 'cancelled',
      conversationId: 46,
      needsHistoryReload: true,
    })
    expect(loadPendingGeneration('chat', 46)).toBeNull()
  })

  it('keeps a cancellation-pending record when the retry also fails', async () => {
    mocks.cancelGeneration.mockRejectedValue(
      new StreamError('network', '取消重试失败'),
    )
    savePendingGeneration({
      generationId: 'gen-cancel-retry-failed',
      conversationId: 47,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 2,
      cancelRequestedAt: Date.now() - 1000,
    })
    const { reply } = createReply()

    const result = await reply.recoverPendingGeneration({
      conversationId: 47,
    })

    expect(result?.status).toBe('cancelling')
    expect(mocks.getGeneration).not.toHaveBeenCalled()
    expect(mocks.resumeChatMessageStream).not.toHaveBeenCalled()
    expect(loadPendingGeneration('chat', 47)).toMatchObject({
      generationId: 'gen-cancel-retry-failed',
      cancelRequestedAt: expect.any(Number),
    })
  })

  it('retries pending cancellations across parallel conversations', async () => {
    savePendingGeneration({
      generationId: 'gen-cancel-a',
      conversationId: 50,
      mode: 'chat',
      startedAt: Date.now() - 1000,
      eventOffset: 1,
      cancelRequestedAt: Date.now() - 2000,
    })
    savePendingGeneration({
      generationId: 'gen-cancel-b',
      conversationId: 51,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 1,
      cancelRequestedAt: Date.now() - 1000,
    })
    const { reply } = createReply()

    const result = await reply.retryPendingCancellations()

    expect(result).toEqual({ attempted: 2, failed: 0 })
    expect(mocks.cancelGeneration).toHaveBeenCalledWith('gen-cancel-a')
    expect(mocks.cancelGeneration).toHaveBeenCalledWith('gen-cancel-b')
    expect(listPendingGenerations('chat')).toHaveLength(0)
  })

  it('keeps only the cancellation that still fails during batch retry', async () => {
    mocks.cancelGeneration.mockImplementation(async (generationId: string) => {
      if (generationId === 'gen-cancel-b') {
        throw new StreamError('network', '取消重试失败')
      }
      return { generation_id: generationId, conversation_id: 50, status: 'cancelling' }
    })
    savePendingGeneration({
      generationId: 'gen-cancel-a',
      conversationId: 50,
      mode: 'chat',
      startedAt: Date.now() - 1000,
      eventOffset: 1,
      cancelRequestedAt: Date.now() - 2000,
    })
    savePendingGeneration({
      generationId: 'gen-cancel-b',
      conversationId: 51,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 1,
      cancelRequestedAt: Date.now() - 1000,
    })
    const { reply } = createReply()

    const result = await reply.retryPendingCancellations()

    expect(result).toEqual({ attempted: 2, failed: 1 })
    expect(loadPendingGeneration('chat', 50)).toBeNull()
    expect(loadPendingGeneration('chat', 51)?.generationId).toBe(
      'gen-cancel-b',
    )
  })

  it('recovers a selected conversation without deleting parallel tasks', async () => {
    savePendingGeneration({
      generationId: 'gen-parallel-a',
      conversationId: 48,
      mode: 'chat',
      startedAt: Date.now() - 1000,
      eventOffset: 1,
    })
    savePendingGeneration({
      generationId: 'gen-parallel-b',
      conversationId: 49,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 1,
    })
    mocks.getGeneration.mockImplementation(async (generationId: string) =>
      generationSnapshot({
        generation_id: generationId,
        conversation_id: 48,
        event_count: 1,
      }),
    )
    mocks.resumeChatMessageStream.mockImplementation(async function* () {
      yield { content: '会话 A 恢复' }
    })
    const { reply } = createReply()

    await reply.recoverPendingGeneration({ conversationId: 48 })

    expect(mocks.getGeneration).toHaveBeenCalledWith('gen-parallel-a')
    expect(loadPendingGeneration('chat', 48)).toBeNull()
    expect(loadPendingGeneration('chat', 49)?.generationId).toBe(
      'gen-parallel-b',
    )
    expect(listPendingGenerations('chat')).toHaveLength(1)
  })

  it('clears an expired generation when the status endpoint returns 404', async () => {
    savePendingGeneration({
      generationId: 'gen-expired',
      conversationId: null,
      mode: 'chat',
      startedAt: Date.now(),
      eventOffset: 0,
    })
    mocks.getGeneration.mockRejectedValue({ response: { status: 404 } })
    const { reply } = createReply()

    const result = await reply.recoverPendingGeneration()

    expect(loadPendingGeneration('chat')).toBeNull()
    expect(result?.status).toBe('missing')
  })
})
