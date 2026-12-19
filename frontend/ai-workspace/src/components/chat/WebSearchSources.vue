<template>
  <section v-if="sources.length" class="web-sources">
    <header class="sources-head">
      <Globe2 class="w-3.5 h-3.5" />
      <span>搜索来源</span>
      <span class="source-count">{{ sources.length }} 条</span>
      <span v-if="cached" class="cache-badge"> 缓存 </span>
    </header>

    <div class="source-list">
      <a
        v-for="source in sources"
        :key="source.url"
        :href="source.url"
        class="source-row"
        target="_blank"
        rel="noopener noreferrer"
        :title="source.title"
      >
        <div class="source-main">
          <div class="source-title-row">
            <span class="source-title">{{ source.title }}</span>
            <ExternalLink class="source-link-icon" />
          </div>
          <div class="source-meta">
            <span>{{ source.domain }}</span>
            <span v-if="source.publishedAt">· {{ source.publishedAt }}</span>
          </div>
          <p v-if="source.snippet" class="source-snippet">
            {{ source.snippet }}
          </p>
        </div>
      </a>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { ExternalLink, Globe2 } from 'lucide-vue-next'

interface WebSearchSource {
  title: string
  url: string
  domain: string
  snippet: string
  publishedAt?: string
}

const props = defineProps<{
  /** web_search 工具返回的原始结果，渲染前做严格结构校验 */
  result: unknown
}>()

/** 只允许显示 http/https 链接，阻断 javascript: 等危险协议。 */
function safeHttpUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null
  try {
    const parsed = new URL(value)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
    return parsed.toString()
  } catch {
    return null
  }
}

const resultData = computed<Record<string, unknown>>(() => {
  if (!props.result || typeof props.result !== 'object') return {}
  return props.result as Record<string, unknown>
})

const cached = computed(() => resultData.value.cached === true)

const sources = computed<WebSearchSource[]>(() => {
  const rawResults = resultData.value.results
  if (!Array.isArray(rawResults)) return []

  const list: WebSearchSource[] = []
  const seen = new Set<string>()
  for (const item of rawResults) {
    if (!item || typeof item !== 'object') continue
    const row = item as Record<string, unknown>
    const url = safeHttpUrl(row.url)
    if (!url || seen.has(url)) continue
    seen.add(url)

    const parsed = new URL(url)
    const domain =
      typeof row.domain === 'string' && row.domain.trim() ? row.domain.trim() : parsed.hostname
    list.push({
      title: typeof row.title === 'string' && row.title.trim() ? row.title.trim() : domain,
      url,
      domain,
      snippet: typeof row.snippet === 'string' ? row.snippet.trim() : '',
      publishedAt:
        typeof row.published_at === 'string' && row.published_at.trim()
          ? row.published_at.trim()
          : undefined,
    })
  }
  return list
})
</script>

<style scoped>
.web-sources {
  border-top: 1px solid var(--aws-border);
  background: var(--aws-card);
}
.sources-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px 6px;
  color: var(--aws-muted);
  font-size: var(--aws-text-xs);
  font-weight: var(--aws-weight-medium);
}
.source-count {
  color: var(--aws-muted);
  font-weight: var(--aws-weight-normal);
}
.cache-badge {
  margin-left: auto;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--aws-sidebar);
  border: 1px solid var(--aws-border);
  color: var(--aws-muted);
  font-size: 11px;
}
.source-list {
  display: flex;
  flex-direction: column;
}
.source-row {
  display: block;
  padding: 8px 12px;
  border-top: 1px solid color-mix(in srgb, var(--aws-border) 65%, transparent);
  text-decoration: none;
  transition: background-color 0.15s;
}
.source-row:hover {
  background: var(--aws-sidebar);
}
.source-main {
  min-width: 0;
}
.source-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.source-title {
  color: var(--aws-foreground);
  font-size: var(--aws-text-sm);
  font-weight: var(--aws-weight-medium);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.source-link-icon {
  width: 12px;
  height: 12px;
  flex: none;
  color: var(--aws-muted);
}
.source-meta {
  display: flex;
  gap: 4px;
  margin-top: 2px;
  color: var(--aws-muted);
  font-size: 11px;
}
.source-snippet {
  display: -webkit-box;
  margin-top: 4px;
  overflow: hidden;
  color: var(--aws-muted);
  font-size: var(--aws-text-xs);
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
</style>
