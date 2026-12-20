/**
 * 会话相关接口
 */
import { post, get, stream, type StreamOptions } from '@/utils/request'
import { resumeGenerationStream } from './generation'
import type { KnowledgeSource } from './knowledgeChat'

/** 会话类型：普通聊天 / Agent 模式 / 知识库对话 */
export type ConversationType = 'chat' | 'agent' | 'knowledge'

/** 创建会话的请求参数 */
export interface ConversationCreate {
  title: string
  type: ConversationType
}

/** 会话对象（后端 conversations 表） */
export interface Conversation {
  id: number
  user_id: number
  title: string
  type: ConversationType
  /** Agent 会话持久化绑定的知识库 id（进入会话时恢复绑定状态；null=未绑定） */
  knowledge_base_id?: number | null
}

/** 消息对象（后端 messages 表，发送消息接口返回的 assistant 消息） */
export interface ChatMessageDTO {
  id: number
  conversation_id: number
  role: 'user' | 'assistant' | 'system'
  content: string
  created_at: string
  /** 关联的附件文件列表（历史消息加载时展示附件 chip） */
  files?: { id: number; name: string; size: number }[]
  /**
   * 消息附加结果：
   * - Agent 消息：{ tool, status, result }
   * - 知识库问答消息：{ type: 'rag_sources', sources } / { type: 'rag_no_results', kb_id }
   */
  tool_results?: {
    tool?: string
    status?: string
    result?: unknown
    /** 知识库问答记录类型（rag_sources / rag_no_results） */
    type?: string
    /** 知识库问答：检索命中的来源片段（type = rag_sources 时存在） */
    sources?: KnowledgeSource[]
  }[]
}

interface itemsType {
  id: number
  title: string
  type: ConversationType
}

/** 最近会话分页响应（GET /conversations/recent） */
export interface RecentConversation {
  items: itemsType[]
  page: number
  page_size: number
  total: number
}

/** 创建一个新会话 */
export function conversationNew(options: ConversationCreate) {
  return post<Conversation>('/conversations/create', { ...options })
}

/** 获取当前用户最近使用的会话列表（分页，可按 type 过滤） */
export function getRecentConversations(query: {
  page: number
  page_size: number
  type?: ConversationType
}) {
  return get<RecentConversation>('/conversations/recent', query as Record<string, unknown>)
}

/** 查询某个会话的基本信息 */
export function getConversation(conversationId: number) {
  return get<Conversation>(`/conversations/${conversationId}`)
}

/** 查询某个会话的历史消息（按 created_at ASC 排序） */
export function getMessages(conversationId: number) {
  return get<ChatMessageDTO[]>(`/conversations/${conversationId}/messages`)
}

/** 发送消息：后端保存 user message → 调 LLM → 保存 assistant message → 返回 assistant 消息 */
export function sendMessage(conversationId: number, content: string) {
  return post<ChatMessageDTO>(`/conversations/${conversationId}/messages`, { content })
}

/** 普通 Chat 流式请求附加回调（TTFT 与一体化建会话使用） */
export interface ChatStreamOptions extends StreamOptions {
  /** 已上传附件 ID；随首条或后续消息一起提交。 */
  fileIds?: number[]
  /** 后端在首帧 start 事件回传的会话 id（新建会话时用于回填 store） */
  onConversationId?: (id: number) => void
  /** 首帧下发的模型名，用于 TTFT 按模型维度上报 */
  onModel?: (model: string) => void
  /** 首帧或响应头下发的生成任务 id，用于断线恢复和主动取消 */
  onGenerationId?: (id: string) => void
}

/**
 * 流式发送消息：后端保存 user message → 调 LLM → 逐块返回 assistant 内容（SSE/NDJSON）。
 *
 * 两种传输路径：
 * - conversationId 有值：POST /conversations/{id}/messages（已有会话）
 * - conversationId 为 null：POST /conversations/messages（一体化接口，后端先建会话再发送）
 *
 * TTFT 优化：新建会话不再需要前端先创建再发送，省掉一次 RTT；
 * 后端通过 start 事件的 conversation_id 回传新会话 id。
 */
async function* parseChatStream(
  source: AsyncIterable<string>,
  options?: ChatStreamOptions,
) {
  for await (const raw of source) {
    // 概率性非 JSON 帧（纯文本兜底）先走解析，避免把正文误判为业务错误
    let obj: Record<string, unknown>
    try {
      obj = JSON.parse(raw) as Record<string, unknown>
    } catch {
      yield { content: raw }
      continue
    }

    const eventType = obj.type as string | undefined
    // start 帧不包含正文，只用于回传 generation/conversation/model 元信息
    if (eventType === 'start') {
      if (typeof obj.generation_id === 'string') {
        options?.onGenerationId?.(obj.generation_id)
      }
      const id = Number(obj.conversation_id)
      if (Number.isFinite(id) && id > 0) options?.onConversationId?.(id)
      if (typeof obj.model === 'string') options?.onModel?.(obj.model)
      continue
    }
    // 后端业务错误帧需要交给流式错误处理，而不是当作正文渲染
    if (eventType === 'error') {
      throw new Error((obj.message as string) || 'AI 服务调用失败')
    }

    const delta = obj.delta as Record<string, unknown> | undefined
    const choices = obj.choices as { delta?: { content?: string } }[] | undefined
    const text =
      (obj.content as string) ??
      (delta?.content as string) ??
      (choices?.[0]?.delta?.content as string) ??
      ''
    yield { content: text }
  }
}

export async function* sendMessageStream(
  conversationId: number | null,
  content: string,
  options?: ChatStreamOptions,
) {
  const path =
    conversationId == null ? '/conversations/messages' : `/conversations/${conversationId}/messages`
  const payload: Record<string, unknown> =
    conversationId == null ? { content, title: content.slice(0, 30) } : { content }
  if (options?.fileIds?.length) payload.file_ids = options.fileIds
  yield* parseChatStream(stream(path, payload, options), options)
}

export function resumeChatMessageStream(
  generationId: string,
  offset = 0,
  options?: ChatStreamOptions,
) {
  return parseChatStream(
    resumeGenerationStream(generationId, offset, options),
    options,
  )
}

/* -------------------------------------------------------------------------- */
/*  Agent 模式流式接口                                                         */
/* -------------------------------------------------------------------------- */

/** Agent SSE 事件类型 */
export type AgentEvent =
  | { type: 'agent_start'; conversation_id?: number; model?: string }
  | { type: 'text'; content: string }
  | { type: 'tool_start'; tool: string; arguments?: Record<string, unknown> }
  | { type: 'tool_result'; tool: string; status: 'success' | 'error'; result?: unknown }
  | { type: 'done'; message_id: number; tool_results?: { tool: string; status: string; result?: unknown }[] }

/** Agent 流式请求参数 */
export interface AgentStreamParams {
  /** 已上传文件的 ID 列表 */
  fileIds?: number[]
  /** 指定使用的工具列表（不传则由 Agent 自行决定） */
  tools?: string[]
  /**
   * 绑定的知识库 ID：数字=绑定（服务端校验并持久化到会话），
   * null=显式解除会话绑定，undefined=不携带（沿用服务端会话绑定）
   */
  kbId?: number | null
  /** 新建会话时的标题（一体化接口使用） */
  title?: string
}

/** Agent 流式请求附加回调（TTFT 与一体化建会话使用） */
export interface AgentStreamOptions extends StreamOptions {
  /** agent_start 事件回传的会话 id（新建会话时用于回填 store） */
  onConversationId?: (id: number) => void
  /** agent_start 事件回传的模型名，用于 TTFT 按模型维度上报 */
  onModel?: (model: string) => void
  /** Agent 生成任务 id，用于断线恢复和主动取消 */
  onGenerationId?: (id: string) => void
}

/**
 * Agent 流式发送消息：后端 Agent Runtime 执行工具调用，通过 SSE 推送事件。
 *
 * 两种传输路径：
 * - conversationId 有值：POST /agent/{id}/messages（已有会话）
 * - conversationId 为 null：POST /agent/messages（一体化接口，后端先建会话再执行）
 *
 * 事件类型见 AgentEvent：
 * - agent_start: Agent 开始执行（含 conversation_id/model）
 * - text: 增量文本内容（追加到消息）
 * - tool_start: 工具开始执行（含工具名和参数）
 * - tool_result: 工具执行完成（含状态和结果）
 * - done: Agent 执行完成（含最终 message_id）
 *
 * 知识库问答不走本接口，改用 @/api/knowledgeChat 的独立 RAG 端点。
 */
async function* parseAgentStream(
  source: AsyncIterable<string>,
  options?: AgentStreamOptions,
): AsyncGenerator<AgentEvent, void, unknown> {
  for await (const raw of source) {
    let obj: Record<string, unknown>
    try {
      obj = JSON.parse(raw) as Record<string, unknown>
    } catch {
      // 非 JSON 格式，当作纯文本内容
      yield { type: 'text', content: raw }
      continue
    }

    const eventType = obj.type as string
    if (eventType === 'agent_start') {
      if (typeof obj.generation_id === 'string') {
        options?.onGenerationId?.(obj.generation_id)
      }
      const id = Number(obj.conversation_id)
      yield {
        type: 'agent_start',
        conversation_id: Number.isFinite(id) && id > 0 ? id : undefined,
        model: typeof obj.model === 'string' ? obj.model : undefined,
      }
    } else if (eventType === 'text') {
      yield { type: 'text', content: (obj.content as string) ?? '' }
    } else if (eventType === 'tool_start') {
      yield {
        type: 'tool_start',
        tool: (obj.tool as string) ?? '',
        arguments: obj.arguments as Record<string, unknown> | undefined,
      }
    } else if (eventType === 'tool_result') {
      yield {
        type: 'tool_result',
        tool: (obj.tool as string) ?? '',
        status: (obj.status as 'success' | 'error') ?? 'success',
        result: obj.result,
      }
    } else if (eventType === 'error') {
      throw new Error((obj.message as string) || 'Agent 执行失败')
    } else if (eventType === 'done') {
      yield {
        type: 'done',
        message_id: (obj.message_id as number) ?? 0,
        tool_results: obj.tool_results as { tool: string; status: string; result?: unknown }[] | undefined,
      }
    }
    // 未知事件类型忽略
  }
}

export async function* sendAgentMessageStream(
  conversationId: number | null,
  content: string,
  params: AgentStreamParams = {},
  options?: AgentStreamOptions,
): AsyncGenerator<AgentEvent, void, unknown> {
  const payload: Record<string, unknown> = { content }
  if (params.fileIds && params.fileIds.length) payload.file_ids = params.fileIds
  if (params.tools && params.tools.length) payload.tools = params.tools
  // kbId 语义：数字=绑定，null=显式解绑（均需携带），undefined=不携带（沿用服务端绑定）
  if (params.kbId !== undefined) payload.kb_id = params.kbId
  // 新建会话场景：把标题一并交给一体化接口，避免前端预建会话
  if (conversationId == null) payload.title = params.title ?? content.slice(0, 30)

  const path = conversationId == null ? '/agent/messages' : `/agent/${conversationId}/messages`
  yield* parseAgentStream(stream(path, payload, options), options)
}

export function resumeAgentMessageStream(
  generationId: string,
  offset = 0,
  options?: AgentStreamOptions,
) {
  return parseAgentStream(
    resumeGenerationStream(generationId, offset, options),
    options,
  )
}
