<template>
  <div class="md-content">
    <template
      v-for="(seg, i) in segments"
      :key="i"
    >
      <!-- 代码块 -->
      <div
        v-if="seg.type === 'code'"
        class="md-code-block"
      >
        <div class="md-code-header">
          <span class="md-code-lang">{{ seg.lang || 'code' }}</span>
          <button
            type="button"
            class="md-code-copy"
            :title="'复制代码'"
            @click="onCopyCode(seg.code, i)"
          >
            <Check
              v-if="copiedIndex === i"
              class="w-3.5 h-3.5"
            />
            <Copy
              v-else
              class="w-3.5 h-3.5"
            />
            <span class="md-code-copy-text">{{ copiedIndex === i ? '已复制' : '复制' }}</span>
          </button>
        </div>
        <pre class="md-code-pre"><code>{{ seg.code }}</code></pre>
      </div>

      <!-- 文本段（标题/加粗/列表/普通段落） -->
      <!-- eslint-disable vue/no-v-html -->
      <div
        v-else
        class="md-text"
        v-html="seg.html"
      />
      <!-- eslint-enable vue/no-v-html -->
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Copy, Check } from 'lucide-vue-next'
import { parseMarkdown } from '@/utils/markdown'

const props = defineProps<{
  content: string
}>()

const copiedIndex = ref<number | null>(null)
let copiedTimer: ReturnType<typeof setTimeout> | null = null

/**
 * markdown-it 负责标准 Markdown 解析，代码块单独拆出以保留复制按钮。
 */
const segments = computed(() => parseMarkdown(props.content))

/** 复制代码块内容 */
async function onCopyCode(code: string, index: number) {
  try {
    await navigator.clipboard.writeText(code)
    ElMessage.success('已复制')
    copiedIndex.value = index
    if (copiedTimer) clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => {
      copiedIndex.value = null
      copiedTimer = null
    }, 2000)
  } catch {
    ElMessage.error('复制失败')
  }
}

onBeforeUnmount(() => {
  if (copiedTimer) clearTimeout(copiedTimer)
})
</script>

<style scoped>
.md-content {
  display: flex;
  flex-direction: column;
  gap: 8px;
  /* 整体字号增大一号（从默认 14px → 15px） */
  font-size: 15px;
  line-height: 1.7;
}

/* 文本段 */
.md-text :deep(p) {
  margin: 0 0 8px;
  font-size: 1em;
}
.md-text :deep(p:last-child) {
  margin-bottom: 0;
}

/* 加粗标题行：序号用品牌色 + 黑体加粗加大 */
.md-text :deep(.md-heading) {
  margin: 8px 0 4px;
}
.md-text :deep(.md-heading-num) {
  color: var(--aws-primary);
  font-weight: 700;
  font-size: 1.05em;
  margin-right: 4px;
}
.md-text :deep(.md-heading strong) {
  font-size: 1.05em;
}

.md-text :deep(h1) {
  font-size: 1.25em;
  font-weight: 700;
  margin: 8px 0 6px;
}
.md-text :deep(h2) {
  font-size: 1.15em;
  font-weight: 700;
  margin: 8px 0 6px;
}
.md-text :deep(h3) {
  font-size: 1.05em;
  font-weight: 700;
  margin: 6px 0 4px;
}
.md-text :deep(strong) {
  font-weight: 700;
}
.md-text :deep(em) {
  font-style: italic;
}

/* 修复 Tailwind Preflight 导致的列表标记丢失 */
.md-text :deep(ul) {
  margin: 4px 0;
  padding-left: 20px;
  list-style: disc;
}
.md-text :deep(ol) {
  margin: 4px 0;
  padding-left: 20px;
  list-style: decimal;
}
.md-text :deep(li) {
  margin: 2px 0;
}

/* 表格 */
.md-text :deep(.md-table-wrap) {
  overflow-x: auto;
  margin: 8px 0;
  border-radius: 8px;
  border: 1px solid var(--aws-border);
}
.md-text :deep(.md-table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.95em;
}
.md-text :deep(.md-table th) {
  background: var(--aws-sidebar-active);
  font-weight: 700;
  text-align: left;
  padding: 8px 12px;
  border-bottom: 2px solid var(--aws-border);
  white-space: nowrap;
}
.md-text :deep(.md-table td) {
  padding: 6px 12px;
  border-bottom: 1px solid var(--aws-border);
  vertical-align: top;
}
.md-text :deep(.md-table tbody tr:last-child td) {
  border-bottom: none;
}
.md-text :deep(.md-table tbody tr:hover) {
  background: var(--aws-sidebar-active);
}

.md-text :deep(blockquote) {
  border-left: 3px solid var(--aws-primary);
  padding-left: 10px;
  color: var(--aws-muted);
  margin: 4px 0;
}
.md-text :deep(.md-inline-code) {
  background: var(--aws-sidebar-active);
  padding: 1px 5px;
  border-radius: 3px;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 0.9em;
}

/* 重点内容（最后一句话）：加粗加大 */
.md-text :deep(.md-key) {
  font-weight: 700;
  font-size: 1.05em;
  color: var(--aws-foreground);
}

/* 代码块 */
.md-code-block {
  background: #1e293b;
  border-radius: 8px;
  overflow: hidden;
  margin: 4px 0;
}
.md-code-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  background: #334155;
  color: #cbd5e1;
  font-size: 12px;
}
.md-code-lang {
  text-transform: lowercase;
  letter-spacing: 0.5px;
}
.md-code-copy {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: transparent;
  border: none;
  color: #cbd5e1;
  cursor: pointer;
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 4px;
  transition: background 0.15s, color 0.15s;
}
.md-code-copy:hover {
  background: #475569;
  color: #fff;
}
.md-code-copy-text {
  font-size: 12px;
}
.md-code-pre {
  margin: 0;
  padding: 12px;
  overflow-x: auto;
}
.md-code-pre code {
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 13px;
  line-height: 1.6;
  color: #e2e8f0;
  white-space: pre;
}
</style>
