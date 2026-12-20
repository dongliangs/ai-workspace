import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createTtftTracker } from './telemetry'
import {
  sanitizeTelemetryProperties,
  trackError,
  trackEvent,
} from './observability'

describe('observability', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
    localStorage.setItem('aws_auth_state', 'test-token')
    sessionStorage.clear()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })))
  })

  it('sends timings and events under the signed-in account only', () => {
    const tracker = createTtftTracker({ mode: 'chat', isNewConversation: true, isKnowledgeBound: false })
    tracker.finish({ generationId: 'example' })
    trackEvent('message_send')
    localStorage.clear()
    trackEvent('signed_out')
    expect(fetch).toHaveBeenCalledTimes(2)
    for (const [, options] of vi.mocked(fetch).mock.calls) {
      expect(options?.headers).toMatchObject({ Authorization: 'Bearer test-token' })
      expect(options?.body).not.toContain('test-token')
      expect(options?.keepalive).toBe(true)
    }
  })

  it('removes raw content and credentials from telemetry properties', () => {
    const payload = sanitizeTelemetryProperties({
      content: '完整回答',
      password: 'secret',
      email: 'user@example.com',
      content_length: 12,
      nested: {
        token: 'abc',
        status: 'ok',
      },
    })

    expect(payload).toEqual({
      content_length: 12,
      nested: { status: 'ok' },
    })
  })

  it('reports a structured business event with a hashed user id', async () => {
    localStorage.setItem('auth_user', JSON.stringify({ id: 42, email: 'user@example.com' }))

    trackEvent('message_send', { mode: 'chat', content_length: 5 })
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))

    const request = vi.mocked(fetch).mock.calls[0]
    const body = JSON.parse(String(request?.[1]?.body)) as {
      event: string
      properties: Record<string, unknown>
      user_id_hash: string
    }

    expect(body.event).toBe('message_send')
    expect(body.properties).toEqual({ mode: 'chat', content_length: 5 })
    expect(body.user_id_hash).not.toContain('user@example.com')
  })

  it('deduplicates the same frontend error within the debounce window', async () => {
    trackError(new Error('same failure'), { source: 'test' })
    trackError(new Error('same failure'), { source: 'test' })

    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
    const request = vi.mocked(fetch).mock.calls[0]
    const body = JSON.parse(String(request?.[1]?.body)) as {
      event: string
      level: string
    }
    expect(body).toMatchObject({
      event: 'frontend_error',
      level: 'error',
    })
  })
})
