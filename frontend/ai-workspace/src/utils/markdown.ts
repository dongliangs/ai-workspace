import MarkdownIt from 'markdown-it'
import type { Env, Token } from 'markdown-it'

export type MarkdownSegment =
  | { type: 'text'; html: string }
  | { type: 'code'; lang: string; code: string }

const md = new MarkdownIt({
  // 模型输出不可信，禁止原始 HTML；Markdown 语法仍然正常解析。
  html: false,
  // 模型回复经常使用单换行，保留原有可见的换行效果。
  breaks: true,
  linkify: false,
  typographer: false,
})

// 保持现有表格的滚动容器和样式类名。
md.renderer.rules.table_open = () => '<div class="md-table-wrap"><table class="md-table">\n'
md.renderer.rules.table_close = () => '</table></div>\n'

md.renderer.rules.code_inline = (tokens, index) =>
  `<code class="md-inline-code">${md.utils.escapeHtml(tokens[index].content)}</code>`

const defaultLinkOpen = md.renderer.rules.link_open
md.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  tokens[index].attrSet('target', '_blank')
  tokens[index].attrSet('rel', 'noopener noreferrer')
  if (defaultLinkOpen) {
    return defaultLinkOpen(tokens, index, options, env, renderer)
  }
  return renderer.renderToken(tokens, index, options)
}

function createHtmlBlock(html: string): Token {
  const token = new MarkdownIt.Token('html_block', '', 0)
  token.block = true
  token.content = html
  return token
}

function buildHeading(number: string, title: string, env: Env): Token {
  const safeNumber = md.utils.escapeHtml(number)
  const safeTitle = md.renderInline(title, env)
  return createHtmlBlock(
    `<p class="md-heading"><span class="md-heading-num">${safeNumber}</span><strong>${safeTitle}</strong></p>\n`,
  )
}

function findOrderedListEnd(tokens: Token[], start: number): number {
  let depth = 0
  for (let index = start; index < tokens.length; index++) {
    if (tokens[index].type === 'ordered_list_open') depth++
    if (tokens[index].type === 'ordered_list_close') depth--
    if (depth === 0) return index
  }
  return -1
}

/**
 * 保留模型常见的“编号 + 加粗标题”排版：
 * `1. **标题**` 在标准 Markdown 中是单条有序列表，这里继续渲染成项目标题行。
 */
function replaceOrderedBoldHeading(
  tokens: Token[],
  start: number,
  env: Env,
): { token: Token; end: number } | null {
  if (tokens[start].type !== 'ordered_list_open' || tokens[start].level !== 0) {
    return null
  }

  const end = findOrderedListEnd(tokens, start)
  if (end === -1) return null

  const group = tokens.slice(start, end + 1)
  const listItems = group.filter((token) => token.type === 'list_item_open')
  const inlineTokens = group.filter((token) => token.type === 'inline')
  if (listItems.length !== 1 || inlineTokens.length !== 1) return null

  const bold = inlineTokens[0].content.trim().match(/^\*\*(.+)\*\*$/)
  if (!bold) return null

  const listItem = listItems[0]
  const number = `${listItem.info}${listItem.markup}`
  return {
    token: buildHeading(number, bold[1], env),
    end,
  }
}

function replaceBoldParagraphHeading(
  tokens: Token[],
  start: number,
  autoNumber: number,
  env: Env,
): { token: Token; end: number; nextAutoNumber: number } | null {
  if (
    tokens[start]?.level !== 0 ||
    tokens[start]?.type !== 'paragraph_open' ||
    tokens[start + 1]?.type !== 'inline' ||
    tokens[start + 2]?.type !== 'paragraph_close'
  ) {
    return null
  }

  const bold = tokens[start + 1].content.trim().match(/^\*\*(.+)\*\*$/)
  if (!bold) return null

  const content = bold[1]
  const numbered = content.match(/^(\d{1,2}[.．、)）])\s*(.+)$/)
  if (numbered) {
    return {
      token: buildHeading(numbered[1], numbered[2], env),
      end: start + 2,
      nextAutoNumber: autoNumber,
    }
  }

  const isSentence = content.length > 20 || /[。，！？；]$/.test(content)
  if (isSentence) return null

  return {
    token: buildHeading(`${autoNumber}.`, content, env),
    end: start + 2,
    nextAutoNumber: autoNumber + 1,
  }
}

function transformCustomHeadings(tokens: Token[], env: Env): Token[] {
  const output: Token[] = []
  let autoNumber = 1

  for (let index = 0; index < tokens.length; index++) {
    const ordered = replaceOrderedBoldHeading(tokens, index, env)
    if (ordered) {
      output.push(ordered.token)
      index = ordered.end
      continue
    }

    const paragraph = replaceBoldParagraphHeading(tokens, index, autoNumber, env)
    if (paragraph) {
      output.push(paragraph.token)
      autoNumber = paragraph.nextAutoNumber
      index = paragraph.end
      continue
    }

    output.push(tokens[index])
  }

  return output
}

function emphasizeLast(html: string): string {
  const index = html.lastIndexOf('<p>')
  if (index === -1) return html
  return `${html.slice(0, index)}${html.slice(index).replace('<p>', '<p class="md-key">')}`
}

function renderTextTokens(tokens: Token[], env: Env): string {
  if (tokens.length === 0) return ''
  const html = md.renderer.render(
    transformCustomHeadings(tokens, env),
    md.options,
    env,
  )
  return emphasizeLast(html.trim())
}

function codeLanguage(info: string): string {
  return info.trim().match(/^[\w-]+/)?.[0] ?? ''
}

/**
 * 使用 markdown-it 解析 Markdown，并将代码块拆成独立片段，
 * 以便 Vue 继续提供语言标签和复制按钮。
 */
export function parseMarkdown(src: string): MarkdownSegment[] {
  if (!src) return [{ type: 'text', html: '' }]

  const env: Env = {}
  const tokens = md.parse(src, env)
  const segments: MarkdownSegment[] = []
  let textTokens: Token[] = []

  const flushText = () => {
    const html = renderTextTokens(textTokens, env)
    if (html) segments.push({ type: 'text', html })
    textTokens = []
  }

  for (const token of tokens) {
    if (
      (token.type === 'fence' || token.type === 'code_block') &&
      token.level === 0
    ) {
      flushText()
      segments.push({
        type: 'code',
        lang: codeLanguage(token.info),
        code: token.content.replace(/\n$/, ''),
      })
      continue
    }
    textTokens.push(token)
  }
  flushText()

  return segments.length ? segments : [{ type: 'text', html: '' }]
}
