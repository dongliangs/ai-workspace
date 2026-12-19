export interface StreamFrame {
  data: string
  event?: string
  id?: string
}

export interface StreamParser {
  push(text: string): StreamFrame[]
  finish(): StreamFrame[]
}

function consumeLine(buffer: string, final = false): { line: string; rest: string } | null {
  if (!buffer) return null

  const lfIndex = buffer.indexOf('\n')
  const crIndex = buffer.indexOf('\r')
  let index = -1

  if (lfIndex >= 0 && crIndex >= 0) index = Math.min(lfIndex, crIndex)
  else index = Math.max(lfIndex, crIndex)
  if (index < 0) return null

  // A trailing CR may be the first half of CRLF. Wait for the next chunk.
  if (!final && buffer[index] === '\r' && index === buffer.length - 1) return null

  let consume = index + 1
  if (buffer[index] === '\r' && buffer[consume] === '\n') consume += 1

  return {
    line: buffer.slice(0, index),
    rest: buffer.slice(consume),
  }
}

class SseParser implements StreamParser {
  private buffer = ''
  private eventName = ''
  private eventId = ''
  private dataLines: string[] = []
  private started = false

  push(text: string): StreamFrame[] {
    this.buffer += this.stripBom(text)
    return this.drain(false)
  }

  finish(): StreamFrame[] {
    const frames = this.drain(true)
    if (this.buffer) {
      frames.push(...this.processLine(this.buffer))
      this.buffer = ''
    }
    const last = this.dispatch()
    if (last) frames.push(last)
    return frames
  }

  private stripBom(text: string): string {
    if (this.started || !text) return text
    this.started = true
    return text.startsWith('\uFEFF') ? text.slice(1) : text
  }

  private drain(final: boolean): StreamFrame[] {
    const frames: StreamFrame[] = []
    while (true) {
      const next = consumeLine(this.buffer, final)
      if (!next) break
      this.buffer = next.rest
      frames.push(...this.processLine(next.line))
    }
    return frames
  }

  private processLine(line: string): StreamFrame[] {
    if (!line) {
      const frame = this.dispatch()
      return frame ? [frame] : []
    }
    if (line.startsWith(':')) return []

    const colon = line.indexOf(':')
    const field = colon >= 0 ? line.slice(0, colon) : line
    let value = colon >= 0 ? line.slice(colon + 1) : ''
    if (value.startsWith(' ')) value = value.slice(1)

    if (field === 'data') this.dataLines.push(value)
    else if (field === 'event') this.eventName = value
    else if (field === 'id') this.eventId = value
    return []
  }

  private dispatch(): StreamFrame | null {
    if (!this.dataLines.length) {
      this.eventName = ''
      this.eventId = ''
      return null
    }

    const frame: StreamFrame = {
      data: this.dataLines.join('\n'),
    }
    if (this.eventName) frame.event = this.eventName
    if (this.eventId) frame.id = this.eventId

    this.eventName = ''
    this.eventId = ''
    this.dataLines = []
    return frame
  }
}

class NdjsonParser implements StreamParser {
  private buffer = ''
  private started = false

  push(text: string): StreamFrame[] {
    if (!this.started) {
      this.started = true
      if (text.startsWith('\uFEFF')) text = text.slice(1)
    }
    this.buffer += text
    return this.drain(false)
  }

  finish(): StreamFrame[] {
    const frames = this.drain(true)
    const tail = this.buffer.trim()
    this.buffer = ''
    if (tail) frames.push({ data: tail })
    return frames
  }

  private drain(final: boolean): StreamFrame[] {
    const frames: StreamFrame[] = []
    while (true) {
      const next = consumeLine(this.buffer, final)
      if (!next) break
      this.buffer = next.rest
      const data = next.line.trim()
      if (data) frames.push({ data })
    }
    return frames
  }
}

export function createStreamParser(format: 'sse' | 'ndjson'): StreamParser {
  return format === 'ndjson' ? new NdjsonParser() : new SseParser()
}
