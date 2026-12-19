import { get } from '@/utils/request'

export interface QuantileStats {
  count: number
  avg_ms: number | null
  p50_ms: number | null
  p90_ms: number | null
  p95_ms: number | null
  max_ms: number | null
}

export interface TtftModeSummary extends QuantileStats {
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

export interface TelemetrySummary {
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
