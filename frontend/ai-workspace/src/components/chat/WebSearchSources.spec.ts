// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ToolCard from './ToolCard.vue'
import WebSearchSources from './WebSearchSources.vue'

describe('WebSearchSources', () => {
  it('renders safe sources, deduplicates URLs and shows cache state', () => {
    const wrapper = mount(WebSearchSources, {
      props: {
        result: {
          cached: true,
          results: [
            {
              title: 'OpenAI News',
              url: 'https://example.com/news',
              domain: 'example.com',
              snippet: 'Latest AI news',
              published_at: '2026-11-09',
            },
            {
              title: 'Duplicate',
              url: 'https://example.com/news',
              domain: 'example.com',
              snippet: 'duplicate',
            },
            {
              title: 'Unsafe',
              url: 'javascript:alert(1)',
              domain: 'unsafe',
              snippet: 'must not render',
            },
          ],
        },
      },
    })

    const links = wrapper.findAll('a.source-row')
    expect(links).toHaveLength(1)
    expect(links[0]?.attributes('href')).toBe('https://example.com/news')
    expect(links[0]?.attributes('target')).toBe('_blank')
    expect(wrapper.text()).toContain('缓存')
    expect(wrapper.text()).toContain('OpenAI News')
    expect(wrapper.text()).not.toContain('Unsafe')
  })

  it('does not render a source list for malformed results', () => {
    const wrapper = mount(WebSearchSources, {
      props: {
        result: { results: 'not-an-array' },
      },
    })

    expect(wrapper.find('section.web-sources').exists()).toBe(false)
  })

  it('展示网页标题、跳转后的来源与截断提示，过滤非法链接', async () => {
    const tool = { id: 2, tool: 'read_url', status: 'success' as const }
    const result = { url: 'https://example.org/post', title: '示例文章', truncated: true }
    const wrapper = mount(ToolCard, { props: { tool: { ...tool, result } } })
    expect(wrapper.text()).toContain('读取网页')
    expect(wrapper.get('a').text()).toBe('示例文章')
    expect(wrapper.get('a').attributes('href')).toBe(result.url)
    expect(wrapper.text()).toContain('部分正文')
    await wrapper.setProps({ tool: { ...tool, result: { url: 'javascript:void(0)' } } })
    expect(wrapper.find('a').exists()).toBe(false)
  })

  it('renders web search sources inside the tool card', () => {
    const wrapper = mount(ToolCard, {
      props: {
        tool: {
          id: 1,
          tool: 'web_search',
          status: 'success',
          arguments: { query: 'AI news' },
          result: {
            results: [
              {
                title: 'AI News',
                url: 'https://example.com/ai',
                domain: 'example.com',
                snippet: 'Latest news',
              },
            ],
          },
        },
      },
    })

    expect(wrapper.text()).toContain('联网搜索')
    expect(wrapper.find('section.web-sources').exists()).toBe(true)
    expect(wrapper.find('a.source-row').attributes('href')).toBe('https://example.com/ai')
  })
})
