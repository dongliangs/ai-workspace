import { describe, expect, it } from 'vitest'
import { createStreamParser } from './streamParser'

describe('createStreamParser', () => {
  it('parses SSE events split across LF, CRLF and arbitrary chunks', () => {
    const parser = createStreamParser('sse')
    const frames = [
      ...parser.push('event: message\r'),
      ...parser.push('\nid: 7\r\ndata: first\r'),
      ...parser.push('\ndata: second\r\n\r\n'),
    ]

    expect(frames).toEqual([
      {
        event: 'message',
        id: '7',
        data: 'first\nsecond',
      },
    ])
  })

  it('ignores comments and keeps multiline data', () => {
    const parser = createStreamParser('sse')
    const frames = parser.push(': heartbeat\n\ndata: one\ndata: two\n\n')

    expect(frames).toEqual([{ data: 'one\ntwo' }])
  })

  it('dispatches a residual SSE event when the stream ends', () => {
    const parser = createStreamParser('sse')

    expect(parser.push('data: last')).toEqual([])
    expect(parser.finish()).toEqual([{ data: 'last' }])
  })

  it('handles [DONE] as a normal frame for request-layer termination', () => {
    const parser = createStreamParser('sse')

    expect(parser.push('data: [DONE]\n\n')).toEqual([{ data: '[DONE]' }])
  })

  it('parses NDJSON with CRLF and a final line without newline', () => {
    const parser = createStreamParser('ndjson')
    const frames = [
      ...parser.push('{"a":1}\r'),
      ...parser.push('\n{"b":'),
      ...parser.push('2}'),
      ...parser.finish(),
    ]

    expect(frames).toEqual([
      { data: '{"a":1}' },
      { data: '{"b":2}' },
    ])
  })
})
