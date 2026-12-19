import { describe, expect, it } from 'vitest'
import { parseMarkdown } from './markdown'

function htmlOf(source: string): string {
  return parseMarkdown(source)
    .map((segment) => (segment.type === 'text' ? segment.html : segment.code))
    .join('\n')
}

describe('parseMarkdown', () => {
  it('parses fenced code blocks into copyable segments', () => {
    const segments = parseMarkdown('说明\n\n```ts\nconst value = 1\n```\n\n结束')

    expect(segments).toHaveLength(3)
    expect(segments[1]).toEqual({
      type: 'code',
      lang: 'ts',
      code: 'const value = 1',
    })
  })

  it('keeps an unfinished fence renderable during streaming', () => {
    const segments = parseMarkdown('```js\nconsole.log("streaming")')

    expect(segments).toEqual([
      {
        type: 'code',
        lang: 'js',
        code: 'console.log("streaming")',
      },
    ])
  })

  it('renders tables and inline code with existing project classes', () => {
    const html = htmlOf(
      '| 名称 | 状态 |\n| --- | --- |\n| `marked` | 可用 |',
    )

    expect(html).toContain('class="md-table-wrap"')
    expect(html).toContain('class="md-table"')
    expect(html).toContain('class="md-inline-code"')
    expect(html).toContain('<table')
  })

  it('preserves custom numbered and bold heading rendering', () => {
    const html = htmlOf(
      '1. **体验方式不同**\n\n**重点功能**\n\n**4. 性能优化**',
    )

    expect(html).toContain('<span class="md-heading-num">1.</span>')
    expect(html).toContain('<span class="md-heading-num">1.</span><strong>重点功能</strong>')
    expect(html).toContain('<span class="md-heading-num">4.</span><strong>性能优化</strong>')
    expect(html).not.toContain('<ol>')
  })

  it('does not turn long bold sentences into headings', () => {
    const html = htmlOf('**这是一段超过二十个字符并用于强调的普通句子。**')

    expect(html).not.toContain('md-heading')
    expect(html).toContain('<strong>')
  })

  it('does not turn bold list items into custom headings', () => {
    const html = htmlOf('- **列表项**')

    expect(html).toContain('<ul>')
    expect(html).toContain('<strong>列表项</strong>')
    expect(html).not.toContain('md-heading')
  })

  it('escapes raw HTML instead of executing it', () => {
    const html = htmlOf('<script>alert("xss")</script>')

    expect(html).not.toContain('<script>')
    expect(html).toContain('&lt;script&gt;')
  })

  it('adds safe attributes to links', () => {
    const html = htmlOf('[OpenAI](https://openai.com)')

    expect(html).toContain('target="_blank"')
    expect(html).toContain('rel="noopener noreferrer"')
  })

  it('rejects javascript links', () => {
    const html = htmlOf('[危险链接](javascript:alert(1))')

    expect(html).not.toContain('href="javascript:')
  })

  it('emphasizes the last paragraph in each text segment', () => {
    const html = htmlOf('第一段\n\n最后一段\n\n```js\nconst value = 1\n```')

    expect(html).toContain('<p class="md-key">最后一段</p>')
  })
})
