import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { getBenchmarkReport, startBenchmark, type BenchmarkReport } from '@/api/benchmarking'
import BenchmarkPanel from './BenchmarkPanel.vue'

vi.mock('@/api/benchmarking', () => ({
  getBenchmarkSuites: vi.fn().mockResolvedValue([{ mode: 'rag', version: 'rag-zh-v1', total: 10 }]),
  getBenchmarkRuns: vi.fn().mockResolvedValue([]),
  getBenchmarkReport: vi.fn(),
  startBenchmark: vi.fn(),
}))

it('starts a benchmark and displays the completed report after polling', async () => {
  vi.useFakeTimers()
  const running: BenchmarkReport = {
    mode: 'rag',
    id: 'benchmark-id',
    version: 'rag-zh-v1',
    total: 10,
    status: 'running',
    model: 'test-model',
    started_at: '2026-12-20T08:00:00Z',
    finished_at: null,
    configuration: { embedding_model: 'test-embedding', top_k: 5, score_threshold: 0.3, fast_reply: true },
    summary: { processed: 0, passed: 0, failed: 0, errors: 0, metrics: {} },
    cases: [],
  }
  vi.mocked(startBenchmark).mockResolvedValue(running)
  vi.mocked(getBenchmarkReport).mockResolvedValue({
    ...running,
    status: 'completed',
    summary: {
      processed: 10, passed: 8, failed: 1, errors: 1,
      metrics: { case_pass_rate: { numerator: 8, denominator: 10, value: 0.8 } },
    },
    cases: [{
      id: 'rag-02', category: '多片段', input: '测试问题', duration_ms: 300,
      status: 'failed', metrics: {}, expected: { answers: ['20'] }, actual: { answer: '23' },
    }],
  })
  const wrapper = mount(BenchmarkPanel)
  try {
    await flushPromises()
    await wrapper.get('article button').trigger('click')
    await flushPromises()
    expect(startBenchmark).toHaveBeenCalledWith('rag')
    expect(wrapper.get('progress').attributes('max')).toBe('10')
    expect(wrapper.get('article button').attributes()).toHaveProperty('disabled')

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(getBenchmarkReport).toHaveBeenCalledWith('benchmark-id')
    expect(wrapper.find('progress').exists()).toBe(false)
    expect(wrapper.text()).toContain('80.0%')
    expect(wrapper.get('details').text()).toContain('测试问题')
    expect(wrapper.get('details').text()).toContain('23')
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})
