import { get, post } from '@/utils/request'

export interface QuantileStats {
  count: number
  avg_ms: number | null
  p50_ms: number | null
  p90_ms: number | null
  p95_ms: number | null
  max_ms: number | null
}

export interface TtftModeSummary extends QuantileStats {
  headers: QuantileStats
  after_headers: QuantileStats
  render: QuantileStats
  duration: QuantileStats
  mode: string
  errors: number
  stopped: number
}

export interface TelemetryEventSummary {
  event: string
  level: string
  count: number
}

export interface RecentTelemetryError {
  occurred_at: string
  event: string
  message: string
  route: string
  source: string
}

export interface Review {
  relevant?: string[] | null
  claims?: number | null
  supported?: number | null
  correct_calls?: number | null
  success?: boolean | null
  first_attempt?: boolean | null
}

export interface Sample {
  generation_id: string
  conversation_id: number
  message_id: number | null
  mode: 'knowledge' | 'agent'
  ended_at: string
  status: string
  text_frames: number
  kb_id: number | null
  input_tokens: number | null
  output_tokens: number | null
  reported_calls: number
  calls: number
  duration_ms: number
  chunks: string[]
  tools: { name: string; ok: boolean }[]
  retries: number
  limit_hit: boolean
  violations: number
  review: Review | null
}

export function reviewSample(id: string, data: Review) {
  return post<null>(`/telemetry/samples/${encodeURIComponent(id)}/review`, { ...data })
}

export function reviewDocuments(kb: number, page: number) {
  return get<{ items: { id: number; filename: string; chunk_count: number }[]; total: number }>(
    `/knowledge-bases/${kb}/documents`, { page, page_size: 20 },
  )
}

export function reviewChunks(kb: number, doc: number, start: number) {
  return get<{ index: number; text: string }[]>(
    `/knowledge-bases/${kb}/documents/${doc}/chunks`, { start, count: 10 },
  )
}

interface Ratio { numerator: number; denominator: number; value: number | null }

export interface TelemetrySummary {
  samples: Sample[]
  quality: {
    k: number
    rag_reviewed: number
    agent_reviewed: number
    recall: Ratio
    precision: Ratio
    faithfulness: Ratio
    task_success: Ratio
    first_success: Ratio
    tool_accuracy: Ratio
    recovery: Ratio
  }
  stages: {
    mode: string
    count: number
    retrieval: QuantileStats
    first_output: QuantileStats
    first_text: QuantileStats
    tool: QuantileStats
    single_frame: number
    violations: number
    calls: number
    reported_calls: number
    input_tokens: number | null
    output_tokens: number | null
  }[]
  generated_at: string
  window_minutes: number
  total_requests: number
  completed_requests: number
  error_requests: number
  stopped_requests: number
  success_rate: number
  ttft: QuantileStats
  network_ttft: QuantileStats
  render_ttft: QuantileStats
  by_mode: TtftModeSummary[]
  events: TelemetryEventSummary[]
  recent_errors: RecentTelemetryError[]
}

export function getTelemetrySummary(windowMinutes = 1440) {
  return get<TelemetrySummary>('/telemetry/summary', {
    window_minutes: windowMinutes,
  })
}
