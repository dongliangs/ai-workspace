import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import QualityPanel from './QualityPanel.vue'
import { reviewSample } from '@/api/telemetry'

vi.mock('@/api/conversation', () => ({
  getMessages: async () => [
    { role: 'user', id: 1, content: '原问题' },
    { role: 'assistant', id: 2, content: '原回答' },
  ],
  resumeAgentMessageStream: async function* () {
    yield { type: 'tool_start', tool: 'calculator', arguments: { expression: '1+2' } }
  },
}))
vi.mock('@/api/telemetry', () => ({
  reviewSample: vi.fn().mockResolvedValue(null),
  reviewDocuments: async () => ({ items: [{ id: 23, filename: '参考.txt', chunk_count: 2 }], total: 1 }),
  reviewChunks: async () => [{ index: 0, text: '检索命中' }, { index: 1, text: '漏检的原文' }],
}))

it('复核可查看漏检原文，切换到 Agent 后仅提交本次任务的标注', async () => {
  const rate = { numerator: 0, denominator: 0, value: null }
  const base = {
    status: 'completed', text_frames: 2, conversation_id: 1, message_id: 2,
    duration_ms: 200, ended_at: new Date().toISOString(), review: null,
    retries: 0, violations: 0, limit_hit: false, input_tokens: 21, output_tokens: 7,
    reported_calls: 1, calls: 1, kb_id: null, chunks: [],
  }
  const wrapper = mount(QualityPanel, { props: { summary: {
    stages: [],
    quality: {
      k: 5, rag_reviewed: 0, agent_reviewed: 0,
      recall: rate, precision: rate, faithfulness: rate, recovery: rate,
      task_success: rate, first_success: rate, tool_accuracy: rate,
    },
    samples: [
      { ...base, generation_id: 'rag', kb_id: 3, mode: 'knowledge', chunks: ['23:0'], tools: [] },
      { ...base, generation_id: 'agent', mode: 'agent', tools: [{ name: 'calculator', ok: true }] },
    ],
  } } })
  const picker = wrapper.get('select')
  await picker.setValue('rag')
  await flushPromises()
  expect(wrapper.text()).toContain('原回答')
  await wrapper.get('form button').trigger('click')
  await flushPromises()
  await wrapper.get('form select').setValue('23')
  await flushPromises()
  expect(wrapper.text()).toContain('漏检的原文')
  for (const btn of wrapper.findAll('article button')) await btn.trigger('click')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(reviewSample).toHaveBeenCalledWith('rag', { relevant: ['23:0', '23:1'] })
  await picker.setValue('agent')
  await wrapper.get('form button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('1+2')
  for (const field of wrapper.findAll('form select')) await field.setValue('yes')
  await wrapper.get('input').setValue('1')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(reviewSample).toHaveBeenCalledWith('agent', { success: true, first_attempt: true, correct_calls: 1 })
  expect(wrapper.emitted('saved')).toHaveLength(2)
  wrapper.unmount()
})
