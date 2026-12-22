<template>
  <section class="benchmark" aria-labelledby="benchmark-title">
    <header>
      <h2 id="benchmark-title">自动化基准评测</h2>
      <p>使用内置标准测试集运行当前模型，生成逐题结果和汇总指标。</p>
    </header>

    <div class="suites">
      <article v-for="suite in suites" :key="suite.mode" class="suite">
        <div>
          <h3>{{ modeLabel[suite.mode] }}</h3>
          <p>{{ suite.total }} 道样本 · {{ suite.version }}</p>
        </div>
        <button
          type="button"
          :disabled="starting || Boolean(activeId)"
          @click="start(suite.mode)"
        >
          运行{{ suite.mode === 'rag' ? ' RAG' : ' Agent' }}评测
        </button>
      </article>
    </div>

    <p v-if="error" class="error" role="alert">
      {{ error }}
      <button type="button" @click="load">刷新</button>
    </p>

    <div v-if="runs.length" class="history">
      <label for="benchmark-run">历史报告</label>
      <select id="benchmark-run" v-model="selectedId" @change="loadSelected">
        <option v-for="run in runs" :key="run.id" :value="run.id">
          {{ modeLabel[run.mode] }} · {{ formatTime(run.started_at) }} · {{ statusLabel[run.status] }}
        </option>
      </select>
      <span v-if="activeId && selectedId !== activeId">另有一批评测运行中</span>
    </div>
    <p v-else-if="suites.length">运行一组评测后，报告会保存在这里。</p>

    <template v-if="report">
      <div class="report-head" aria-live="polite">
        <strong>{{ statusLabel[report.status] }} · {{ report.summary.processed }} / {{ report.total }}</strong>
        <span>通过 {{ report.summary.passed }} · 未通过 {{ report.summary.failed }} · 执行异常 {{ report.summary.errors }}</span>
        <span>{{ report.model }} · {{ report.version }} · Top-{{ report.configuration.top_k }}</span>
      </div>
      <progress
        v-if="report.status === 'running'"
        aria-label="评测进度"
        :value="report.summary.processed"
        :max="report.total"
      />

      <dl class="metrics">
        <div v-for="(metric, name) in report.summary.metrics" :key="name">
          <dt>{{ metricLabel[name] || name }}</dt>
          <dd>{{ formatRatio(metric.value) }}</dd>
          <small v-if="metric.denominator">{{ metric.numerator }} / {{ metric.denominator }}</small>
        </div>
      </dl>

      <div v-if="report.cases.length" class="cases">
        <details v-for="item in report.cases" :key="item.id">
          <summary>
            <span>{{ item.id }} · {{ item.category }}</span>
            <strong :class="item.status">{{ caseLabel[item.status] }}</strong>
            <span>{{ item.duration_ms }} ms</span>
          </summary>
          <p>{{ item.input }}</p>
          <p v-if="item.error" class="error">{{ item.error }}</p>
          <template v-else>
            <div class="case-metrics">
              <span v-for="(metric, name) in item.metrics" :key="name">
                {{ metricLabel[name] || name }} {{ formatRatio(metric.value) }}
              </span>
            </div>
            <div class="evidence">
              <div><h4>标准答案和判分依据</h4><pre>{{ JSON.stringify(item.expected, null, 2) }}</pre></div>
              <div><h4>模型输出和执行记录</h4><pre>{{ JSON.stringify(item.actual, null, 2) }}</pre></div>
            </div>
          </template>
        </details>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import {
  getBenchmarkReport, getBenchmarkRuns, getBenchmarkSuites, startBenchmark,
  type BenchmarkMode, type BenchmarkReport, type BenchmarkRun, type BenchmarkSuite,
} from '@/api/benchmarking'

const modeLabel = { rag: 'RAG 知识问答', agent: 'Agent 工具执行' }
const statusLabel = { running: '执行中', completed: '已完成', interrupted: '已中断', failed: '运行失败' }
const caseLabel = { passed: '通过', failed: '未通过', error: '执行异常' }
const metricLabel: Record<string, string> = {
  case_pass_rate: '样本通过率',
  recall_at_k: 'Recall@K',
  precision_at_k: 'Precision@K',
  mrr_at_k: 'MRR@K',
  answer_accuracy: '答案准确率',
  citation_precision: '引用准确率',
  grounded_answer: '有依据的正确回答率',
  abstention_accuracy: '无答案拒答率',
  task_success: '任务完成率',
  tool_precision: '工具调用准确率',
  tool_recall: '预期步骤覆盖率',
  clean_trace: '工具轨迹达标率',
}

const suites = ref<BenchmarkSuite[]>([])
const runs = ref<BenchmarkRun[]>([])
const report = ref<BenchmarkReport>()
const selectedId = ref('')
const activeId = ref('')
const starting = ref(false)
const error = ref('')
let timer: ReturnType<typeof setTimeout> | undefined
let disposed = false

const formatTime = (time: string) => new Date(time).toLocaleString()
const formatRatio = (value: number | null) => value == null ? '—' : `${(value * 100).toFixed(1)}%`

function remember(run: BenchmarkRun) {
  runs.value = [run, ...runs.value.filter((item) => item.id !== run.id)]
    .sort((a, b) => b.started_at.localeCompare(a.started_at))
    .slice(0, 20)
}

function schedulePoll() {
  clearTimeout(timer)
  if (!activeId.value || disposed) return
  timer = setTimeout(async () => {
    const id = activeId.value
    try {
      const current = await getBenchmarkReport(id)
      if (disposed || id !== activeId.value) return
      remember(current)
      if (selectedId.value === id) report.value = current
      if (current.status !== 'running') activeId.value = ''
      error.value = ''
      schedulePoll()
    } catch {
      if (!disposed && id === activeId.value) error.value = '无法读取评测进度，请刷新后重试。'
    }
  }, 2000)
}

async function loadSelected() {
  const id = selectedId.value
  if (!id) return
  if (report.value?.id !== id) report.value = undefined
  try {
    const current = await getBenchmarkReport(id)
    if (disposed || selectedId.value !== id) return
    const previous = report.value
    if (previous?.id === id && (previous.summary.processed > current.summary.processed
      || (previous.status !== 'running' && current.status === 'running'))) return
    report.value = current
    if (current.status === 'running') {
      activeId.value = id
      schedulePoll()
    }
  } catch {
    if (!disposed && selectedId.value === id) error.value = '评测报告读取失败，请刷新后重试。'
  }
}

async function load() {
  error.value = ''
  try {
    const [available, history] = await Promise.all([getBenchmarkSuites(), getBenchmarkRuns()])
    if (disposed) return
    suites.value = available
    runs.value = history
    activeId.value = history.find((run) => run.status === 'running')?.id ?? ''
    selectedId.value = history.find((run) => run.id === selectedId.value)?.id ?? history[0]?.id ?? ''
    await loadSelected()
    schedulePoll()
  } catch {
    if (!disposed) error.value = '评测数据读取失败，请刷新后重试。'
  }
}

async function start(mode: BenchmarkMode) {
  starting.value = true
  error.value = ''
  try {
    const run = await startBenchmark(mode)
    if (disposed) return
    remember(run)
    activeId.value = run.id
    selectedId.value = run.id
    report.value = run
    schedulePoll()
  } catch (err) {
    if (disposed) return
    const status = (err as { response?: { status?: number } }).response?.status
    error.value = status === 409 ? '已有评测执行中，请稍后再试。' : '评测启动失败，请重试。'
  } finally {
    starting.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
})
</script>

<style scoped>
.benchmark {
  margin-bottom: 16px;
  padding: 18px;
  background: var(--aws-card);
  border: 1px solid var(--aws-border);
  border-radius: 10px;
  font-size: 13px;
}
h2, h3, h4, p, dl, dd { margin: 0; }
h2 { font-size: 16px; }
h3, h4 { font-size: 13px; font-weight: 600; }
p, small, dt, .report-head span, .history span { color: var(--aws-muted); }
p { margin: 4px 0; line-height: 1.6; }
.suites, .evidence { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr)); gap: 10px; }
.suites, .history, .report-head, .metrics, .cases { margin-top: 14px; }
.suite, .metrics div, details { padding: 10px 12px; border: 1px solid var(--aws-border); border-radius: 8px; }
.suite, .history, .report-head, summary, .case-metrics { display: flex; gap: 8px 14px; align-items: center; flex-wrap: wrap; }
.suite { justify-content: space-between; }
button, select {
  padding: 5px 9px;
  color: var(--aws-foreground);
  border: 1px solid var(--aws-border);
  border-radius: 6px;
  background: var(--aws-background);
}
button:not(:disabled), summary { cursor: pointer; }
button:disabled { opacity: 0.55; }
select { max-width: 100%; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(132px, 1fr)); gap: 8px; }
dd { font-size: 19px; font-weight: 600; }
progress { width: 100%; accent-color: var(--aws-primary); }
details + details { margin-top: 6px; }
summary::before { content: '▸'; }
details[open] summary::before { content: '▾'; }
summary strong { margin-left: auto; }
.passed { color: var(--aws-success); }
.error, .failed { color: #b43f39; }
.evidence, .case-metrics { margin-top: 8px; }
pre { max-height: 220px; overflow: auto; overflow-wrap: anywhere; white-space: pre-wrap; font-size: 12px; }
</style>
