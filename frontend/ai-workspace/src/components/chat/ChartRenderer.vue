<template>
  <div class="chart-wrapper">
    <div ref="chartRef" class="chart-canvas"></div>
    <div class="chart-toolbar">
      <button class="chart-btn" @click="downloadPng">
        <Download :size="14" />
        下载图片
      </button>
      <button class="chart-btn" @click="downloadData">
        <FileSpreadsheet :size="14" />
        下载数据
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
// ECharts 按需引入：只注册后端 generate_chart 会用到的三种图表（bar/line/pie）及
// 对应组件，避免全量打包（全量约 1.1MB，按需可降到几百 KB）。
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import {
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  GridComponent,
  DatasetComponent,
  TransformComponent,
  AxisPointerComponent,
} from 'echarts/components'
import { LabelLayout, UniversalTransition } from 'echarts/features'
import { CanvasRenderer } from 'echarts/renderers'
import { Download, FileSpreadsheet } from 'lucide-vue-next'

// 注册按需引入的图表类型、组件与渲染器
echarts.use([
  BarChart,
  LineChart,
  PieChart,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  GridComponent,
  DatasetComponent,
  TransformComponent,
  AxisPointerComponent,
  LabelLayout,
  UniversalTransition,
  CanvasRenderer,
])

const props = defineProps<{
  option: Record<string, unknown>
  title?: string
}>()

const chartRef = ref<HTMLDivElement>()
let chart: echarts.ECharts | null = null

interface ChartSeries {
  type?: string
  name?: string
  data?: unknown[]
}

interface PieDatum {
  name?: unknown
  value?: unknown
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function csvCell(value: unknown): string {
  return String(value ?? '').replace(/,/g, '，')
}

function initChart() {
  if (!chartRef.value) return
  chart = echarts.init(chartRef.value)
  chart.setOption(props.option as echarts.EChartsCoreOption, true)
}

function resize() {
  chart?.resize()
}

/** 下载 PNG：利用 ECharts getDataURL */
function downloadPng() {
  if (!chart) return
  const url = chart.getDataURL({
    type: 'png',
    pixelRatio: 2,
    backgroundColor: '#fff',
  })
  const a = document.createElement('a')
  a.href = url
  a.download = `${props.title || 'chart'}_${Date.now()}.png`
  a.click()
}

/** 下载数据：从 echarts option 提取 categories + values → CSV */
function downloadData() {
  const opt = props.option
  const series = Array.isArray(opt.series) ? opt.series as ChartSeries[] : []
  if (!series.length) return

  // 提取分类轴
  let categories: string[] = []
  const xAxis = asRecord(opt.xAxis)
  const angleAxis = asRecord(opt.angleAxis)
  if (Array.isArray(xAxis?.data)) {
    categories = xAxis.data.map(String)
  } else if (Array.isArray(angleAxis?.data)) {
    categories = angleAxis.data.map(String)
  }

  // 饼图特殊处理：series.data = [{name, value}]
  const isPie = series.some(s => s.type === 'pie')
  let csv = ''
  if (isPie) {
    const pieData = (series[0].data ?? []) as PieDatum[]
    csv = '分类,值\n'
    pieData.forEach(d => {
      csv += `${csvCell(d.name)},${csvCell(d.value)}\n`
    })
  } else {
    // 柱状图/折线图：分类 + 每个系列
    const header = ['分类', ...series.map(s => csvCell(s.name || 'series'))].join(',')
    csv = header + '\n'
    const maxLen = series.reduce(
      (max, item) => Math.max(max, item.data?.length ?? 0),
      categories.length,
    )
    for (let i = 0; i < maxLen; i++) {
      const row = [
        csvCell(categories[i]),
        ...series.map(s => csvCell(s.data?.[i])),
      ].join(',')
      csv += row + '\n'
    }
  }

  // 加 BOM 防中文乱码
  const blob = new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${props.title || 'data'}_${Date.now()}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

onMounted(() => {
  nextTick(initChart)
  window.addEventListener('resize', resize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  chart?.dispose()
  chart = null
})

watch(() => props.option, () => {
  chart?.setOption(props.option as echarts.EChartsCoreOption, true)
}, { deep: true })
</script>

<style scoped>
.chart-wrapper {
  margin-top: 8px;
  border: 1px solid var(--aws-border);
  border-radius: var(--aws-radius-md);
  overflow: hidden;
  background: var(--aws-card);
}
.chart-canvas {
  width: 100%;
  height: 320px;
}
.chart-toolbar {
  display: flex;
  gap: 8px;
  padding: 8px 12px;
  border-top: 1px solid var(--aws-border);
  background: var(--aws-sidebar);
}
.chart-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 12px;
  border: 1px solid var(--aws-border);
  border-radius: var(--aws-radius-sm);
  background: var(--aws-card);
  color: var(--aws-foreground);
  font-size: var(--aws-text-xs);
  cursor: pointer;
  transition: all 0.2s;
}
.chart-btn:hover {
  border-color: var(--aws-primary);
  color: var(--aws-primary);
  background: color-mix(in srgb, var(--aws-primary) 6%, transparent);
}
</style>
