<template>
  <section class="observability-page">
    <header class="page-head">
      <div>
        <p class="eyebrow">
          AI WorkSpace · Evaluation
        </p>
        <h1>运行监控与质量评测</h1>
        <p class="page-sub">
          浏览器耗时、模型调用和质量评测均按当前账号统计。
        </p>
      </div>
      <div class="head-actions">
        <label class="window-field">
          <span>时间范围</span>
          <select
            v-model.number="windowMinutes"
            @change="loadSummary"
          >
            <option :value="60">最近 1 小时</option>
            <option :value="1440">最近 24 小时</option>
            <option :value="10080">最近 7 天</option>
          </select>
        </label>
        <button
          type="button"
          class="refresh-btn"
          :disabled="loading"
          @click="loadSummary"
        >
          <RefreshCw
            :size="16"
            :class="{ spin: loading }"
          />
          刷新
        </button>
      </div>
    </header>

    <div
      v-if="error"
      class="error-banner"
    >
      <AlertTriangle :size="18" />
      <span>{{ error }}</span>
      <button
        type="button"
        @click="loadSummary"
      >
        重试
      </button>
    </div>

    <div class="metric-grid">
      <article class="metric">
        <span class="metric-label">流式请求</span>
        <strong>{{ summary?.total_requests ?? 0 }}</strong>
        <small>窗口内 {{ windowText }}</small>
      </article>
      <article class="metric">
        <span class="metric-label">请求完成率</span>
        <strong>{{ formatRate(summary?.success_rate) }}</strong>
        <small>{{ summary?.completed_requests ?? 0 }} 次完成</small>
      </article>
      <article class="metric accent">
        <span class="metric-label">TTFT P50</span>
        <strong>{{ formatMs(summary?.ttft.p50_ms) }}</strong>
        <small>P90 {{ formatMs(summary?.ttft.p90_ms) }}</small>
      </article>
      <article class="metric">
        <span class="metric-label">TTFT P95</span>
        <strong>{{ formatMs(summary?.ttft.p95_ms) }}</strong>
        <small>最大 {{ formatMs(summary?.ttft.max_ms) }}</small>
      </article>
      <article class="metric warning">
        <span class="metric-label">异常请求</span>
        <strong>{{ summary?.error_requests ?? 0 }}</strong>
        <small>成功与异常分开统计</small>
      </article>
      <article class="metric">
        <span class="metric-label">用户停止</span>
        <strong>{{ summary?.stopped_requests ?? 0 }}</strong>
        <small>不计入错误率</small>
      </article>
    </div>

    <div class="split-grid">
      <section class="panel">
        <div class="panel-head">
          <div>
            <h2>分模式 TTFT</h2>
            <p>成功请求，排除续传。分段为 P50，完整耗时为平均值。各列分位数不能直接相加。</p>
          </div>
          <Activity :size="18" />
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>模式</th>
                <th>样本</th>
                <th>P50</th>
                <th>P90</th>
                <th>P95</th>
                <th>等响应头</th>
                <th>响应头到正文</th>
                <th>渲染</th>
                <th>完整耗时</th>
                <th>异常 / 停止</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in summary?.by_mode ?? []"
                :key="item.mode"
              >
                <td class="mode-cell">
                  {{ modeLabel(item.mode) }}
                </td>
                <td>{{ item.count }}</td>
                <td>{{ formatMs(item.p50_ms) }}</td>
                <td>{{ formatMs(item.p90_ms) }}</td>
                <td>{{ formatMs(item.p95_ms) }}</td>
                <td>{{ formatMs(item.headers?.p50_ms) }}</td>
                <td>{{ formatMs(item.after_headers?.p50_ms) }}</td>
                <td>{{ formatMs(item.render?.p50_ms) }}</td>
                <td>{{ formatMs(item.duration?.avg_ms) }}</td>
                <td>{{ item.errors }} / {{ item.stopped }}</td>
              </tr>
              <tr v-if="!summary?.by_mode.length">
                <td
                  colspan="10"
                  class="empty-cell"
                >
                  当前窗口暂无 TTFT 样本
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div>
            <h2>阶段拆分</h2>
            <p>首段正文到达前包含网络、检索、工具和模型等待。</p>
          </div>
          <Timer :size="18" />
        </div>
        <div class="stage-list">
          <div class="stage-row">
            <span>请求到首段正文</span>
            <strong>{{ formatMs(summary?.network_ttft.p50_ms) }}</strong>
            <small>P90 {{ formatMs(summary?.network_ttft.p90_ms) }}</small>
          </div>
          <div class="stage-row">
            <span>Render TTFT</span>
            <strong>{{ formatMs(summary?.render_ttft.p50_ms) }}</strong>
            <small>P90 {{ formatMs(summary?.render_ttft.p90_ms) }}</small>
          </div>
          <div class="stage-row">
            <span>平均 TTFT</span>
            <strong>{{ formatMs(summary?.ttft.avg_ms) }}</strong>
            <small>{{ summary?.ttft.count ?? 0 }} 个有效样本</small>
          </div>
        </div>
      </section>
    </div>

    <BenchmarkPanel />

    <QualityPanel
      v-if="summary?.quality"
      :summary="summary"
      @saved="loadSummary"
    />

    <div class="split-grid lower">
      <section class="panel">
        <div class="panel-head">
          <div>
            <h2>业务事件</h2>
            <p>页面、流式、工具和错误事件计数。</p>
          </div>
          <BarChart3 :size="18" />
        </div>
        <div class="event-list">
          <div
            v-for="item in summary?.events ?? []"
            :key="`${item.level}:${item.event}`"
            class="event-row"
          >
            <span
              class="level-dot"
              :class="`level-${item.level}`"
            />
            <code>{{ item.event }}</code>
            <strong>{{ item.count }}</strong>
          </div>
          <p
            v-if="!summary?.events.length"
            class="empty-copy"
          >
            当前窗口暂无业务事件
          </p>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div>
            <h2>最近异常</h2>
            <p>按错误指纹去重后上报，避免刷屏。</p>
          </div>
          <ShieldAlert :size="18" />
        </div>
        <div class="error-list">
          <article
            v-for="item in summary?.recent_errors ?? []"
            :key="`${item.occurred_at}:${item.message}`"
            class="error-row"
          >
            <div class="error-meta">
              <span>{{ item.source }}</span>
              <time>{{ formatTime(item.occurred_at) }}</time>
            </div>
            <p>{{ item.message }}</p>
            <code>{{ item.route }}</code>
          </article>
          <p
            v-if="!summary?.recent_errors.length"
            class="empty-copy"
          >
            当前窗口暂无前端异常
          </p>
        </div>
      </section>
    </div>

    <footer class="page-foot">
      <span>自动刷新 30 秒</span>
      <span>数据保存在数据库中，按所选时间范围展示</span>
      <span v-if="summary">更新于 {{ formatTime(summary.generated_at) }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import BenchmarkPanel from './BenchmarkPanel.vue'
import QualityPanel from './QualityPanel.vue'
import {
  Activity,
  AlertTriangle,
  BarChart3,
  RefreshCw,
  ShieldAlert,
  Timer,
} from 'lucide-vue-next'
import {
  getTelemetrySummary,
  type TelemetrySummary,
} from '@/api/telemetry'

defineOptions({ name: 'ObservabilityView' })

const summary = ref<TelemetrySummary | null>(null)
const loading = ref(false)
const error = ref('')
const windowMinutes = ref(1440)
let refreshTimer: ReturnType<typeof setInterval> | null = null

const windowText = computed(() => {
  if (windowMinutes.value === 60) return '1 小时'
  if (windowMinutes.value === 10080) return '7 天'
  return '24 小时'
})

function formatMs(value: number | null | undefined): string {
  return typeof value === 'number' ? `${Math.round(value)} ms` : '--'
}

function formatRate(value: number | undefined): string {
  return typeof value === 'number' ? `${(value * 100).toFixed(1)}%` : '--'
}

function formatTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString('zh-CN', { hour12: false })
}

function modeLabel(mode: string): string {
  if (mode === 'agent') return 'Agent'
  if (mode === 'knowledge') return '知识库'
  return '普通 Chat'
}

async function loadSummary() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    summary.value = await getTelemetrySummary(windowMinutes.value)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '可观测性数据加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void loadSummary()
  refreshTimer = setInterval(() => {
    if (!document.hidden) void loadSummary()
  }, 30_000)
})

onBeforeUnmount(() => {
  if (refreshTimer) clearInterval(refreshTimer)
  refreshTimer = null
})
</script>

<style scoped>
.observability-page {
  max-width: 1440px;
  margin: 0 auto;
}

.page-head,
.head-actions,
.panel-head,
.event-row,
.error-meta,
.page-foot {
  display: flex;
  align-items: center;
}

.page-head {
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 22px;
}

.eyebrow {
  margin: 0 0 8px;
  color: var(--aws-primary);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

h1,
h2,
p {
  margin: 0;
}

h1 {
  font-size: 26px;
  line-height: 1.2;
}

.page-sub,
.panel-head p {
  margin-top: 6px;
  color: var(--aws-muted);
  font-size: 13px;
}

.head-actions {
  gap: 10px;
}

.window-field {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--aws-muted);
  font-size: 12px;
}

select,
.refresh-btn,
.error-banner button {
  border: 1px solid var(--aws-border);
  border-radius: 7px;
  background: var(--aws-card);
  color: var(--aws-foreground);
}

select {
  height: 36px;
  padding: 0 30px 0 10px;
}

.refresh-btn {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 36px;
  padding: 0 14px;
  cursor: pointer;
}

.refresh-btn:disabled {
  cursor: wait;
  opacity: 0.65;
}

.spin {
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.error-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 16px;
  padding: 12px 14px;
  border: 1px solid color-mix(in srgb, #dc2626 30%, var(--aws-border));
  border-radius: 8px;
  background: color-mix(in srgb, #dc2626 7%, var(--aws-card));
  color: #b91c1c;
  font-size: 13px;
}

.error-banner span {
  flex: 1;
}

.error-banner button {
  padding: 5px 10px;
  cursor: pointer;
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.metric {
  min-height: 118px;
  padding: 16px;
  border: 1px solid var(--aws-border);
  border-radius: 8px;
  background: var(--aws-card);
}

.metric-label,
.metric small {
  display: block;
  color: var(--aws-muted);
  font-size: 12px;
}

.metric strong {
  display: block;
  margin: 12px 0 8px;
  font-size: 26px;
  line-height: 1;
}

.metric.accent {
  border-color: color-mix(in srgb, var(--aws-primary) 35%, var(--aws-border));
}

.metric.warning strong {
  color: #b45309;
}

.split-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) minmax(320px, 0.8fr);
  gap: 16px;
  margin-bottom: 16px;
}

.panel {
  min-width: 0;
  border: 1px solid var(--aws-border);
  border-radius: 8px;
  background: var(--aws-card);
  overflow: hidden;
}

.panel-head {
  justify-content: space-between;
  gap: 16px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--aws-border);
}

.panel-head h2 {
  font-size: 15px;
}

.table-wrap {
  overflow-x: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

th,
td {
  padding: 11px 14px;
  border-bottom: 1px solid var(--aws-border);
  text-align: left;
  white-space: nowrap;
}

th {
  color: var(--aws-muted);
  font-size: 11px;
  font-weight: 600;
}

tbody tr:last-child td {
  border-bottom: none;
}

.mode-cell {
  font-weight: 600;
}

.empty-cell,
.empty-copy {
  padding: 28px 16px;
  color: var(--aws-muted);
  font-size: 13px;
  text-align: center;
}

.stage-list,
.event-list,
.error-list {
  padding: 4px 18px 16px;
}

.stage-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 4px 12px;
  padding: 14px 0;
  border-bottom: 1px solid var(--aws-border);
}

.stage-row:last-child {
  border-bottom: none;
}

.stage-row small {
  grid-column: 2;
  color: var(--aws-muted);
  font-size: 11px;
  text-align: right;
}

.event-row {
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--aws-border);
}

.event-row:last-child {
  border-bottom: none;
}

.event-row code {
  flex: 1;
  overflow: hidden;
  color: var(--aws-foreground);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.level-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #16a34a;
}

.level-warn {
  background: #d97706;
}

.level-error {
  background: #dc2626;
}

.error-row {
  padding: 13px 0;
  border-bottom: 1px solid var(--aws-border);
}

.error-row:last-child {
  border-bottom: none;
}

.error-meta {
  justify-content: space-between;
  gap: 12px;
  color: var(--aws-muted);
  font-size: 11px;
}

.error-row p {
  margin: 7px 0;
  font-size: 13px;
  line-height: 1.5;
}

.error-row code {
  color: var(--aws-muted);
  font-size: 11px;
}

.page-foot {
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 12px 20px;
  padding: 4px 2px 16px;
  color: var(--aws-muted);
  font-size: 11px;
}

@media (max-width: 1180px) {
  .metric-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .split-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .page-head {
    align-items: flex-start;
    flex-direction: column;
  }
  .head-actions {
    width: 100%;
    justify-content: space-between;
  }
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
