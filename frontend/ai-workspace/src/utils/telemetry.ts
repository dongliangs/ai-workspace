/**
 * 前端性能埋点（当前聚焦 TTFT：Time To First Token / 首字响应时间）
 * ===========================================================================
 * 指标定义（与《前端架构与工程化分析》§8 对齐）：
 *   TTFT        = 首个非空正文完成前端渲染 - 用户提交
 *   NetworkTTFT = 首个非空正文事件到达 - fetch 开始
 *   RenderTTFT  = 首次正文 DOM 更新完成 - 首个正文事件到达
 *
 * 分维度：mode（chat/agent/knowledge）、model、是否绑定知识库、错误类型。
 *
 * 上报策略：
 *   - 通过 keepalive fetch 发送到 POST /api/telemetry/ttft，页面关闭时也能送达；
 *   - 同时在浏览器内存保留最近 50 条，并派发 `aws:ttft` 事件，方便开发面板/单测消费；
 *   - 上报失败完全静默，绝不影响对话主流程。
 * ===========================================================================
 */

import { sendTelemetry } from './telemetryTransport'

/** 三种对话模式，用于 TTFT 分维度对比 */
export type TtftMode = 'chat' | 'agent' | 'knowledge'

/** 创建 tracker 时已知的维度信息 */
export interface TtftMeta {
  mode: TtftMode
  is_resume?: boolean
  /** 本次是否新建会话（新建会话包含建会话的耗时，需要单独观察） */
  isNewConversation: boolean
  /** 本次请求是否绑定了知识库（Agent 绑定 / 知识库问答均为 true） */
  isKnowledgeBound: boolean
}

/** 一条完整的 TTFT 记录（字段与后端 api/telemetry.py 保持一致） */
export interface TtftRecord extends TtftMeta {
  is_new_conversation: boolean
  is_knowledge_bound: boolean
  trace_id: string
  generation_id?: string | null
  model: string | null
  conversation_id: number | null
  /** 以下 *_at 均为 epoch 毫秒，便于日志平台跨端对齐 */
  request_start_at: number
  headers_at: number | null
  headers_ms: number | null
  after_headers_ms: number | null
  first_event_at: number | null
  first_non_empty_text_at: number | null
  first_render_at: number | null
  /** 以下为派生耗时，单位毫秒 */
  ttft_ms: number | null
  network_ttft_ms: number | null
  render_ttft_ms: number | null
  total_duration_ms: number | null
  chunk_count: number
  error_code: string | null
  user_stopped: boolean
}

/** 上报接口地址：与 utils/request.ts 使用同一套环境变量拼接规则 */
const BASE_URL =
  (import.meta.env.VITE_APP_API_BASE_URL as string | undefined) ?? 'http://127.0.0.1:8000'
const API_PREFIX = (import.meta.env.VITE_GLOB_API_URL as string | undefined) ?? '/api'
const TELEMETRY_URL = `${BASE_URL}${API_PREFIX}/telemetry/ttft`

/** 浏览器内存保留的最近记录数，供开发排查使用 */
const LOCAL_KEEP = 50

/** performance.now() 的 epoch 毫秒换算，保证各时间点可直接横向比较 */
function wallNow(): number {
  return Math.round(performance.timeOrigin + performance.now())
}

/** trace_id：优先原生 UUID，降级为时间戳随机串 */
function createTraceId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `ttft-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/** 静默上报：失败不影响任何业务逻辑 */
function report(record: TtftRecord) {
  // 开发面板 / 本地排障：保留环形缓冲并广播事件
  const holder = window as unknown as { __AWS_TTFT__?: TtftRecord[] }
  const list = holder.__AWS_TTFT__ ?? []
  list.push(record)
  if (list.length > LOCAL_KEEP) list.splice(0, list.length - LOCAL_KEEP)
  holder.__AWS_TTFT__ = list
  window.dispatchEvent(new CustomEvent<TtftRecord>('aws:ttft', { detail: record }))

  if (import.meta.env.DEV) {
    // 生产构建会移除 console，这里仅开发态输出，便于边开发边看首字耗时
    console.debug('[ttft]', record)
  }

  // keepalive：页面跳转/关闭时仍尽量送出最后一条指标
  sendTelemetry(TELEMETRY_URL, record)
}

/**
 * 创建一次流式请求的 TTFT 计时器。
 *
 * 调用顺序建议：
 *   markFetchStart → markHeaders → markFirstEvent
 *   → markFirstText →（Vue 完成 DOM 更新后）markFirstRender → finish
 */
export function createTtftTracker(meta: TtftMeta) {
  const traceId = createTraceId()
  const startedWall = wallNow()
  const startedPerf = performance.now()

  let fetchStartPerf: number | null = null
  let headersWall: number | null = null
  let firstEventWall: number | null = null
  let firstTextWall: number | null = null
  let firstRenderPerf: number | null = null
  let firstRenderWall: number | null = null
  let model: string | null = null
  let conversationId: number | null = null
  let chunkCount = 0
  let reported = false

  return {
    /** 供业务事件与异常上报关联同一条流式请求。 */
    getTraceId() {
      return traceId
    },
    /** fetch 即将发出的时间点（建连 + 网络等待的起点） */
    markFetchStart() {
      if (fetchStartPerf === null) fetchStartPerf = performance.now()
    },
    /** 收到响应头的时间点（响应头已包含服务端处理耗时） */
    markHeaders() {
      if (headersWall === null) headersWall = wallNow()
    },
    /** 收到任意一个流事件的时间点 */
    markFirstEvent() {
      if (firstEventWall === null) firstEventWall = wallNow()
    },
    /** 收到第一个非空正文增量（尚未渲染） */
    markFirstText() {
      if (firstTextWall === null) firstTextWall = wallNow()
    },
    /** 首次正文完成 Vue DOM 更新；调用方需在 nextTick 中执行 */
    markFirstRender() {
      if (firstRenderPerf === null) {
        firstRenderPerf = performance.now()
        firstRenderWall = wallNow()
      }
    },
    /** 从 start 事件补充模型名（用于按模型分维度） */
    setModel(value?: string | null) {
      if (value) model = value
    },
    /** 从 start/agent_start 事件补充后端创建的会话 id */
    setConversationId(value?: number | null) {
      if (value) conversationId = value
    },
    /** 统计收到的流事件数量（不做逐 token 精细统计） */
    countChunk() {
      chunkCount += 1
    },
    /** 流结束/异常/中断时统一收尾并上报，重复调用只上报一次 */
    finish(opts: { generationId?: string | null; errorCode?: string | null; userStopped?: boolean } = {}) {
      if (reported) return
      reported = true

      const finishedPerf = performance.now()
      const ttftMs =
        firstRenderPerf !== null ? firstRenderPerf - startedPerf : null
      const networkTtftMs =
        firstTextWall !== null && fetchStartPerf !== null
          ? wallNowFromPerf(fetchStartPerf, firstTextWall)
          : null
      const renderTtftMs =
        firstRenderWall !== null && firstTextWall !== null
          ? firstRenderWall - firstTextWall
          : null

      report({
        ...meta,
        is_new_conversation: meta.isNewConversation,
        is_knowledge_bound: meta.isKnowledgeBound,
        trace_id: traceId,
        generation_id: opts.generationId,
        model,
        conversation_id: conversationId,
        request_start_at: startedWall,
        headers_at: headersWall,
        headers_ms: headersWall !== null && fetchStartPerf !== null
          ? Math.max(0, Math.round(wallNowFromPerf(fetchStartPerf, headersWall))) : null,
        after_headers_ms: firstTextWall !== null && headersWall !== null
          ? Math.max(0, firstTextWall - headersWall) : null,
        first_event_at: firstEventWall,
        first_non_empty_text_at: firstTextWall,
        first_render_at: firstRenderWall,
        ttft_ms: ttftMs === null ? null : Math.round(ttftMs),
        network_ttft_ms: networkTtftMs === null ? null : Math.round(networkTtftMs),
        render_ttft_ms: renderTtftMs === null ? null : Math.round(renderTtftMs),
        total_duration_ms: Math.round(finishedPerf - startedPerf),
        chunk_count: chunkCount,
        error_code: opts.errorCode ?? null,
        user_stopped: opts.userStopped ?? false,
      })
    },
  }
}

/** 用 wall clock 差值计算耗时，避免 timeOrigin 取整带来的 1ms 误差累积 */
function wallNowFromPerf(startPerf: number, endWall: number): number {
  return endWall - (performance.timeOrigin + startPerf)
}

/** 供上层做参数类型标注 */
export type TtftTracker = ReturnType<typeof createTtftTracker>
