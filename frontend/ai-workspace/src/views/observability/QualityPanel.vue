<template>
  <section class="quality">
    <header>
      <h2>我的生成记录</h2>
      <p>按生成任务去重。服务端阶段为成功请求 P50，模型首输出含工具指令。用量仅累计已回报的调用。</p>
    </header>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>模式</th><th>次数</th><th>检索</th><th>模型首输出</th><th>工具总耗时</th>
            <th>服务端首段正文</th><th>仅一帧正文</th><th>输入 / 输出 Token</th>
            <th>用量覆盖</th><th>违规拦截</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in summary.stages" :key="row.mode">
            <td>{{ label(row.mode) }}</td><td>{{ row.count }}</td>
            <td>{{ ms(row.retrieval.p50_ms) }}</td><td>{{ ms(row.first_output.p50_ms) }}</td>
            <td>{{ ms(row.tool.p50_ms) }}</td><td>{{ ms(row.first_text.p50_ms) }}</td>
            <td>{{ row.single_frame }}</td>
            <td>{{ row.input_tokens ?? '—' }} / {{ row.output_tokens ?? '—' }}</td>
            <td>{{ row.reported_calls }} / {{ row.calls }}</td><td>{{ row.violations }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <header>
      <h2>质量评测</h2>
      <p>已复核知识库 {{ summary.quality.rag_reviewed }} 条，Agent {{ summary.quality.agent_reviewed }} 条。仅统计有相应标注的样本，悬停查看算法。</p>
    </header>
    <div class="ratios">
      <div v-for="[key, name, hint] in metrics" :key="key" :title="hint">
        <span>{{ name }}</span>
        <strong>{{ rate(summary.quality[key].value) }}</strong>
        <small>{{ summary.quality[key].numerator }} / {{ summary.quality[key].denominator }}</small>
      </div>
    </div>
    <header>
      <h2>样本复核</h2>
      <p>展示所选时间内最近 50 次未取消的知识库与 Agent 生成。复核标注已入库，重复保存会更新原标注。违规仅统计工具范围和参数格式拦截。</p>
    </header>
    <p v-if="!summary.samples.length" class="empty">发起一次知识库问答或 Agent 任务，完成后刷新即可复核。</p>
    <template v-else>
      <select v-model="selected" aria-label="选择复核样本">
        <option value="">选择一次生成查看详情</option>
        <option v-for="s in summary.samples" :key="s.generation_id" :value="s.generation_id">
          {{ s.review ? '已评' : '待评' }} · {{ label(s.mode) }} · {{ new Date(s.ended_at).toLocaleString() }} · 会话 {{ s.conversation_id }} · {{ s.generation_id.slice(0, 8) }}
        </option>
      </select>
      <form v-if="sample" @submit.prevent="save">
        <p>{{ sample.status }} · {{ ms(sample.duration_ms) }} · 正文 {{ sample.text_frames }} 帧 · 模型重试 {{ sample.retries }} 次 · 拦截 {{ sample.violations }} 次 {{ sample.limit_hit ? '· 达到执行上限' : '' }}</p>
        <p>本次输入 / 输出 Token　{{ sample.input_tokens ?? '—' }} / {{ sample.output_tokens ?? '—' }}　用量覆盖 {{ sample.reported_calls }} / {{ sample.calls }}</p>
        <details open>
          <summary>查看原问题和回答</summary>
          <pre>{{ preview }}</pre>
        </details>
        <ReviewEvidence :key="sample.generation_id" :sample="sample" @include="addGold" />
        <template v-if="sample.mode === 'knowledge'">
          <p>实际返回顺序（文档 ID:片段序号）　{{ sample.chunks.join('、') || '无' }}</p>
          <p>请对照完整知识库给出标准集合，含漏检片段。留空跳过该项。忠实度按原文逐条核实。</p>
          <div class="fields">
            <label>全部相关片段<input v-model="gold" placeholder="例如 23:0, 23:2, 41:1"></label>
            <label>可核实断言数<input v-model.number="claims" type="number" min="0" max="10000"></label>
            <label>有依据的断言数<input v-model.number="supported" type="number" min="0" :max="claims || 10000"></label>
          </div>
        </template>
        <template v-else>
          <p>工具记录　{{ sample.tools.map(t => t.name + (t.ok ? ' ✓' : ' ×')).join(' → ') || '无调用' }}</p>
          <p>按原任务目标判断完成情况。工具需名称、参数和调用时机均正确，执行成功不代表选择正确。</p>
          <div class="fields">
            <label>任务结果<select v-model="result" required>
              <option value="">请选择</option>
              <option value="yes" :disabled="sample.status !== 'completed' || sample.limit_hit">已达成</option>
              <option value="no">未达成</option>
            </select></label>
            <label>是否首次提交<select v-model="first" required>
              <option value="">请选择</option>
              <option value="yes">首次</option><option value="no">重新尝试</option>
            </select></label>
            <label v-if="sample.tools.length">正确调用次数<input v-model.number="correct" type="number" min="0" :max="sample.tools.length" placeholder="未核实可留空"></label>
          </div>
        </template>
        <button :disabled="busy">{{ busy ? '保存中…' : '保存复核' }}</button>
        <span role="status">{{ feedback }}</span>
      </form>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ReviewEvidence from './ReviewEvidence.vue'
import { getMessages } from '@/api/conversation'
import { reviewSample, type Review, type TelemetrySummary } from '@/api/telemetry'

const props = defineProps<{ summary: Pick<TelemetrySummary, 'stages' | 'quality' | 'samples'> }>()
const emit = defineEmits<{ saved: [] }>()
const metrics = computed(() => [
  ['recall', '召回率@' + props.summary.quality.k, '命中片段数 / 全部相关片段数'],
  ['precision', '精确率@' + props.summary.quality.k, '命中片段数 /（标注问题数 × K）（不足 K 补空位）'],
  ['faithfulness', '忠实度', '证据支持的断言 / 全部可核实断言'],
  ['task_success', '任务成功率', '达成目标的生成 / 已评生成'],
  ['first_success', '首次成功率', '无错误且成功的首次提交 / 所有首次提交'],
  ['tool_accuracy', '工具调用准确率', '复核正确的调用 / 有调用标注的全部调用'],
  ['recovery', '错误恢复率', '发生错误后仍达成目标的生成 / 有错误的已评生成'],
] as const)
const selected = ref('')
const sample = computed(() => props.summary.samples.find(s => s.generation_id === selected.value))
const gold = ref('')
const claims = ref<number | ''>('')
const supported = ref<number | ''>('')
const correct = ref<number | ''>('')
const result = ref('')
const first = ref('')
const preview = ref('')
const busy = ref(false)
const feedback = ref('')
const label = (mode: string) => mode === 'knowledge' ? '知识库' : mode === 'agent' ? 'Agent' : '普通 Chat'
const ms = (n: number | null) => n == null ? '—' : Math.round(n) + ' ms'
const rate = (n: number | null) => n == null ? '待评' : (n * 100).toFixed(1) + '%'
const choice = (v?: boolean | null) => v == null ? '' : v ? 'yes' : 'no'

watch(selected, async (id) => {
  const row = sample.value
  feedback.value = ''
  if (!row) return
  const review = row.review
  gold.value = review?.relevant?.join(', ') ?? ''
  claims.value = review?.claims ?? ''
  supported.value = review?.supported ?? ''
  correct.value = review?.correct_calls ?? ''
  first.value = choice(review?.first_attempt)
  result.value = choice(review?.success)
  preview.value = '正在读取会话…'
  try {
    const messages = await getMessages(row.conversation_id)
    if (selected.value !== id) return
    const i = messages.findIndex(m => m.id === row.message_id && m.role === 'assistant')
    const question = messages.slice(0, i).reverse().find(m => m.role === 'user')
    preview.value = i < 0 ? '该次生成无可查看的回答' :
      [question?.content, messages[i]?.content].filter(Boolean).join('\n\n')
  } catch {
    if (selected.value === id) preview.value = '无法读取原会话，请核对来源后再标注。'
  }
})

function addGold(key: string) {
  const keys = gold.value.split(/[,，、\s]+/).filter(Boolean)
  gold.value = [...new Set([...keys, key])].join(', ')
}

async function save() {
  const row = sample.value
  if (!row || busy.value) return
  const review: Review = {}
  if (row.mode === 'knowledge') {
    if (gold.value.trim()) review.relevant = gold.value.trim().split(/[,，、\s]+/).filter(Boolean)
    if (claims.value !== '') review.claims = claims.value
    if (supported.value !== '') review.supported = supported.value
  } else {
    review.success = result.value === 'yes'
    review.first_attempt = first.value === 'yes'
    if (correct.value !== '') review.correct_calls = correct.value
  }
  busy.value = true
  feedback.value = ''
  try {
    await reviewSample(row.generation_id, review)
    if (row.generation_id === selected.value) feedback.value = '已保存'
    emit('saved')
  } catch {
    if (row.generation_id === selected.value) feedback.value = '保存失败，请检查标注完整性、片段格式和样本有效期。'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.quality {
  margin-bottom: 16px;
  padding: 18px;
  border: 1px solid var(--aws-border);
  border-radius: 10px;
  background: var(--aws-card);
  font-size: 13px;
}
header { margin-bottom: 14px; }
h2 { margin: 0; font-size: 16px; }
p, small, span { color: var(--aws-muted); line-height: 1.7; margin: 4px 0; }
.table-scroll { overflow-x: auto; margin-bottom: 22px; }
table { width: 100%; border-collapse: collapse; white-space: nowrap; }
td, th { padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--aws-border); }
th { color: var(--aws-muted); font-weight: 500; }
.ratios { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; margin-bottom: 22px; }
.ratios div { padding: 12px; border-radius: 8px; background: color-mix(in srgb, var(--aws-primary) 5%, transparent); }
strong { display: block; font-size: 22px; margin: 6px 0; }
.fields { display: flex; flex-wrap: wrap; gap: 14px; margin: 14px 0; }
label { display: grid; gap: 6px; }
input, select, button { padding: 8px 10px; border: 1px solid var(--aws-border); border-radius: 6px; background: var(--aws-card); color: inherit; max-width: 100%; }
form { margin-top: 12px; }
summary, button { cursor: pointer; color: var(--aws-primary); }
button { margin-right: 10px; border-color: currentColor; }
pre { max-height: 180px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; line-height: 1.65; }
</style>
