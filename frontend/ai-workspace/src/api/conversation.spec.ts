import { expect, it, vi } from 'vitest'
import { sendAgentMessageStream } from './conversation'

vi.mock('@/utils/request', () => ({
  stream: async function* () {
    yield JSON.stringify({ type: 'text', content: '已收到' })
    yield JSON.stringify({ type: 'error', message: '模型超时' })
  },
}))

it('Agent 已输出部分内容后收到错误帧，不能当作正常结束', async () => {
  const stream = sendAgentMessageStream(1, '问题')
  expect((await stream.next()).value).toEqual({ type: 'text', content: '已收到' })
  await expect(stream.next()).rejects.toThrow('模型超时')
})
