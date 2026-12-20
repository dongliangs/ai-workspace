<template>
  <div v-if="sample.kb_id">
    <button type="button" :disabled="loading" @click="list(1)">浏览知识库原文</button>
    <template v-if="docs">
      <select aria-label="复核文档" :value="doc?.id ?? ''" :disabled="loading" @change="choose">
        <option disabled value="">选择文档</option>
        <option v-for="d in docs.items" :key="d.id" :value="d.id" :disabled="!d.chunk_count">
          {{ d.id }} · {{ d.filename }}（{{ d.chunk_count }} 段）
        </option>
      </select>
      <button v-if="page > 1" type="button" :disabled="loading" @click="list(page - 1)">上一批文档</button>
      <button v-if="page * 20 < docs.total" type="button" :disabled="loading" @click="list(page + 1)">下一批文档</button>
    </template>
    <div v-if="doc">
      <p>当前索引中的片段。请核对版本，忠实度只看生成时实际返回的片段。</p>
      <button type="button" :disabled="loading || !start" @click="read(start - 10)">前十段</button>
      <button type="button" :disabled="loading || start + 10 >= doc.chunk_count" @click="read(start + 10)">后十段</button>
      <div class="evidence">
        <article v-for="c in chunks" :key="c.index">
          <button type="button" @click="emit('include', keyOf(c.index))">添加 {{ keyOf(c.index) }}</button>
          <strong v-if="sample.chunks.includes(keyOf(c.index))">本次已返回</strong>
          <pre>{{ c.text }}</pre>
        </article>
      </div>
    </div>
  </div>
  <div v-else-if="sample.mode === 'agent' && sample.tools.length">
    <button type="button" :disabled="loading" @click="inspect">查看本次工具参数</button>
    <pre v-if="calls.length">{{ calls.join('\n') }}</pre>
  </div>
  <p role="status">{{ loading ? '正在读取…' : notice }}</p>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { resumeAgentMessageStream } from '@/api/conversation'
import { reviewChunks, reviewDocuments, type Sample } from '@/api/telemetry'

const props = defineProps<{ sample: Sample }>()
const emit = defineEmits<{ include: [key: string] }>()
type Documents = Awaited<ReturnType<typeof reviewDocuments>>
const docs = ref<Documents>()
const doc = ref<Documents['items'][number]>()
const chunks = ref<Awaited<ReturnType<typeof reviewChunks>>>([])
const calls = ref<string[]>([])
const page = ref(1)
const start = ref(0)
const notice = ref('')
const loading = ref(false)
const keyOf = (i: number) => `${doc.value?.id}:${i}`

async function load(action: () => Promise<void>) {
  notice.value = ''
  loading.value = true
  try {
    await action()
  } catch {
    notice.value = '原始记录已过期或不可用。无法核实时请将对应标注留空。'
  } finally {
    loading.value = false
  }
}

function list(n: number) {
  const kb = props.sample.kb_id
  if (!kb) return
  return load(async () => {
    docs.value = await reviewDocuments(kb, n)
    page.value = n
    doc.value = undefined
    if (!docs.value.total) notice.value = '当前知识库没有文档'
  })
}

function choose(event: Event) {
  const id = Number((event.target as HTMLSelectElement).value)
  doc.value = docs.value?.items.find(d => d.id === id)
  return read(0)
}

function read(offset: number) {
  const kb = props.sample.kb_id
  const id = doc.value?.id
  if (!kb || !id) return
  chunks.value = []
  start.value = offset
  return load(async () => {
    chunks.value = await reviewChunks(kb, id, offset)
    if (!chunks.value.length) notice.value = '此页没有可读取的片段'
  })
}

function inspect() {
  return load(async () => {
    const items: string[] = []
    for await (const e of resumeAgentMessageStream(props.sample.generation_id)) {
      if (e.type === 'tool_start') items.push(e.tool + ' ' + JSON.stringify(e.arguments))
    }
    calls.value = items
    notice.value = '仅回放已缓存的调用，不会重新执行。被拦截的参数不展示原值。'
  })
}
</script>

<style scoped>
button, select { border: 1px solid var(--aws-border); background: var(--aws-card); color: inherit; margin: 4px 8px 4px 0; padding: 6px; max-width: 100%; border-radius: 6px; cursor: pointer; }
button, strong { color: var(--aws-primary); }
button:disabled { opacity: .5; cursor: default; }
.evidence, pre { max-height: 300px; overflow: auto; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; }
p { color: var(--aws-muted); }
</style>
