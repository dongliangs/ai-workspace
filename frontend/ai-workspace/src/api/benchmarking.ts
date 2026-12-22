import { get, post } from '@/utils/request'

export type BenchmarkMode = 'rag' | 'agent'
export type BenchmarkStatus = 'running' | 'completed' | 'interrupted' | 'failed'

export interface BenchmarkRatio {
  numerator: number
  denominator: number
  value: number | null
}

export interface BenchmarkSuite {
  mode: BenchmarkMode
  version: string
  total: number
}

export interface BenchmarkCase {
  id: string
  category: string
  input: string
  status: 'passed' | 'failed' | 'error'
  duration_ms: number
  metrics: Record<string, BenchmarkRatio>
  expected?: Record<string, unknown>
  actual?: Record<string, unknown>
  error?: string
}

export interface BenchmarkRun extends BenchmarkSuite {
  id: string
  status: BenchmarkStatus
  model: string
  started_at: string
  finished_at: string | null
  configuration: {
    embedding_model: string
    top_k: number
    score_threshold: number
    fast_reply: boolean
  }
  summary: {
    processed: number
    passed: number
    failed: number
    errors: number
    metrics: Record<string, BenchmarkRatio>
  }
}

export interface BenchmarkReport extends BenchmarkRun {
  cases: BenchmarkCase[]
}

export const getBenchmarkSuites = () => get<BenchmarkSuite[]>('/benchmarks/suites')
export const getBenchmarkRuns = () => get<BenchmarkRun[]>('/benchmarks/runs')
export const startBenchmark = (mode: BenchmarkMode) =>
  post<BenchmarkReport>('/benchmarks/runs', { mode })
export const getBenchmarkReport = (id: string) =>
  get<BenchmarkReport>(`/benchmarks/runs/${encodeURIComponent(id)}`)
