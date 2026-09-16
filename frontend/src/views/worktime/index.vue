<template>
  <div class="worktime-page">
    <div class="page-header">
      <h2>工时分析</h2>
      <div class="header-actions">
        <el-radio-group v-model="period" size="small" @change="reload">
          <el-radio-button value="this_quarter">本季</el-radio-button>
          <el-radio-button value="this_month">本月</el-radio-button>
          <el-radio-button value="this_year">本年</el-radio-button>
        </el-radio-group>
        <el-date-picker v-model="dateRange" type="daterange" value-format="YYYY-MM-DD"
          format="YYYY-MM-DD" start-placeholder="开始日期" end-placeholder="结束日期"
          size="small" class="range-picker" @change="reload" />
        <el-button type="primary" size="small" :icon="Download" :loading="exporting"
          @click="onExport">导出 Excel</el-button>
      </div>
    </div>

    <el-card shadow="never" class="filter-card">
      <div class="filter-row">
        <el-select v-model="filters.customer_id" clearable filterable placeholder="客户"
          size="small" class="filter-item" @change="reload">
          <el-option v-for="item in customerOptions" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
        <el-select v-model="filters.engineer_id" clearable filterable placeholder="工程师"
          size="small" class="filter-item" @change="reload">
          <el-option v-for="item in engineerOptions" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
        <el-select v-model="filters.status" clearable placeholder="任务状态"
          size="small" class="filter-item" @change="reload">
          <el-option v-for="item in statusOptions" :key="item" :label="item" :value="item" />
        </el-select>
        <el-checkbox v-model="filters.include_running" @change="reload">含进行中</el-checkbox>
        <el-button size="small" :icon="Search" @click="reload">查询</el-button>
      </div>
    </el-card>

    <el-row :gutter="12" class="stat-row">
      <el-col :xs="12" :sm="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">任务数</div>
          <div class="stat-value">{{ totals.task_count || 0 }}</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">总人天</div>
          <div class="stat-value">{{ totals.person_days || 0 }}</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">总跨度</div>
          <div class="stat-value">{{ totals.total_text || '-' }}</div>
        </el-card>
      </el-col>
      <el-col :xs="12" :sm="6">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">缺失阶段 / 进行中</div>
          <div class="stat-value">
            {{ totals.missing_phase_count || 0 }} / {{ totals.running_count || 0 }}
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="12">
      <el-col :xs="24" :lg="12">
        <el-card shadow="never" class="chart-card">
          <template #header>
            <div class="section-header"><span>客户工时（Top20 + 其他）</span></div>
          </template>
          <div v-if="customerBars.length" ref="customerRef" class="chart" />
          <el-empty v-else description="暂无工时数据" :image-size="60" />
        </el-card>
      </el-col>
      <el-col :xs="24" :lg="12">
        <el-card shadow="never" class="chart-card">
          <template #header>
            <div class="section-header"><span>月度分布与阶段占比</span></div>
          </template>
          <div v-if="monthRows.length" ref="monthRef" class="chart" />
          <el-empty v-else description="暂无月度数据" :image-size="60" />
          <div class="share-wrap">
            <div class="share-bar">
              <span v-for="part in phaseShare" :key="part.label" class="share-seg"
                :style="{ width: part.percent + '%', background: part.color }"
                :title="`${part.label} ${part.percent.toFixed(1)}%`" />
            </div>
            <div class="share-legend">
              <span v-for="part in phaseShare" :key="part.label">
                <i class="legend-dot" :style="{ background: part.color }" />
                {{ part.label }} {{ part.percent.toFixed(1) }}%
              </span>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never" class="chart-card">
      <template #header>
        <div class="section-header">
          <span>任务级甘特</span>
          <span v-if="ganttTruncated" class="hint">数据超过 {{ GANTT_LIMIT }} 条，仅展示前 {{ GANTT_LIMIT }} 条，请缩小筛选范围</span>
        </div>
      </template>
      <div v-if="ganttItems.length" class="gantt-scroll">
        <div ref="ganttRef" class="gantt-chart" :style="{ height: ganttHeight + 'px' }" />
      </div>
      <el-empty v-else description="暂无可绘制的任务" :image-size="60" />
      <div class="mobile-hint">手机端可左右滑动查看任务时间轴</div>
    </el-card>

    <el-card shadow="never" class="table-card">
      <template #header>
        <div class="section-header">
          <span>任务明细</span>
          <span v-if="dataset?.truncated" class="hint">明细超过 1000 条，仅展示前 1000 条</span>
        </div>
      </template>
      <DataTable ref="tableRef" :columns="detailColumns" :fetch-data="fetchDetailRows"
        row-key="id" :column-settings="{ storageKey: 'cols_worktime' }" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Download, Search } from '@element-plus/icons-vue'
import * as echarts from 'echarts/core'
import { BarChart, CustomChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import DataTable, { type DataColumn } from '@/components/DataTable.vue'
import { fetchEntityMeta, mergeFieldMeta } from '@/api/meta'
import {
  exportWorktime, fetchWorktime,
  type WorktimeCustomerBucket, type WorktimeData, type WorktimeQuery, type WorktimeTask,
} from '@/api/reports'
import { handleExportResult } from '@/utils/export'
import { TASK_STATUS, TASK_STATUS_TAG } from '@/utils/status'
import { useUiStore } from '@/stores/ui'
import { useEcharts } from '@/utils/useEcharts'
import type { PageResult } from '@/types'

echarts.use([BarChart, CustomChart, GridComponent, LegendComponent, TooltipComponent, SVGRenderer])

const GANTT_LIMIT = 200

const ui = useUiStore()

/** 读取当前主题语义 token；图表色不写死，跟随明暗主题重绘。 */
function cssVar(name: string) {
  if (typeof document === 'undefined') return ''
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

const phaseColors = computed(() => {
  void ui.effectiveTheme
  return {
    travel_out: cssVar('--el-color-primary'),
    wait: cssVar('--el-color-warning'),
    work: cssVar('--el-color-success'),
    travel_back: cssVar('--el-color-info'),
    fallback: cssVar('--el-text-color-placeholder') || cssVar('--itsm-text-muted'),
  }
})
const dataset = ref<WorktimeData | null>(null)
const loading = ref(false)
const exporting = ref(false)
const tableRef = ref<InstanceType<typeof DataTable>>()
const period = ref('this_quarter')
const dateRange = ref<string[]>([])
const filters = reactive<{
  customer_id: number | null
  engineer_id: number | null
  status: string
  include_running: boolean
}>({
  customer_id: null,
  engineer_id: null,
  status: '',
  include_running: true,
})

const statusOptions = Object.values(TASK_STATUS)
const totals = computed(() => dataset.value?.totals || {
  task_count: 0, person_days: 0, total_seconds: 0, total_text: '',
  travel_out_seconds: 0, wait_seconds: 0, work_seconds: 0, travel_back_seconds: 0,
  missing_phase_count: 0, running_count: 0,
})
const customerOptions = computed(() => dataset.value?.options?.customers || [])
const engineerOptions = computed(() => dataset.value?.options?.engineers || [])

function buildParams(): WorktimeQuery {
  const params: WorktimeQuery = {
    period: period.value,
    include_running: filters.include_running ? '1' : '0',
  }
  if (filters.customer_id) params.customer_id = filters.customer_id
  if (filters.engineer_id) params.engineer_id = filters.engineer_id
  if (filters.status) params.status = filters.status
  if (dateRange.value?.length === 2) {
    params.date_from = dateRange.value[0]
    params.date_to = dateRange.value[1]
    delete params.period
  }
  return params
}

async function reload() {
  loading.value = true
  try {
    dataset.value = await fetchWorktime(buildParams())
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

async function onExport() {
  exporting.value = true
  try {
    const result = await exportWorktime(buildParams())
    handleExportResult(result)
    ui.toast(result.truncated ? '明细超过 1000 条，仅导出前 1000 条' : '已导出', result.truncated ? 'warning' : 'success')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    exporting.value = false
  }
}

function formatHours(seconds: number | null | undefined) {
  const value = Number(seconds || 0)
  if (!value) return '0'
  const hours = value / 3600
  return `${Number.isInteger(hours) ? hours : hours.toFixed(1)}h`
}

const customerBars = computed<WorktimeCustomerBucket[]>(() => {
  const rows = [...(dataset.value?.by_customer || [])]
  if (rows.length <= 20) return rows
  const top = rows.slice(0, 20)
  const rest = rows.slice(20).reduce<WorktimeCustomerBucket>((acc, item) => ({
    ...acc,
    task_count: acc.task_count + item.task_count,
    person_days: acc.person_days + item.person_days,
    travel_out_seconds: acc.travel_out_seconds + item.travel_out_seconds,
    wait_seconds: acc.wait_seconds + item.wait_seconds,
    work_seconds: acc.work_seconds + item.work_seconds,
    travel_back_seconds: acc.travel_back_seconds + item.travel_back_seconds,
    total_seconds: acc.total_seconds + item.total_seconds,
  }), {
    customer_id: -1, customer_name: '其他', task_count: 0, person_days: 0,
    travel_out_seconds: 0, wait_seconds: 0, work_seconds: 0, travel_back_seconds: 0,
    total_seconds: 0, total_text: '',
  })
  return [...top, rest]
})
const monthRows = computed(() => dataset.value?.by_month || [])
const phaseShare = computed(() => {
  const parts = [
    { label: '去程', seconds: totals.value.travel_out_seconds || 0, color: phaseColors.value.travel_out },
    { label: '等待', seconds: totals.value.wait_seconds || 0, color: phaseColors.value.wait },
    { label: '现场', seconds: totals.value.work_seconds || 0, color: phaseColors.value.work },
    { label: '返程', seconds: totals.value.travel_back_seconds || 0, color: phaseColors.value.travel_back },
  ]
  const sum = parts.reduce((acc, part) => acc + part.seconds, 0)
  return parts.map((part) => ({ ...part, percent: sum ? (part.seconds / sum) * 100 : 0 }))
})

const customerRef = ref<HTMLElement>()
const monthRef = ref<HTMLElement>()
const ganttRef = ref<HTMLElement>()

const customerOption = computed(() => ({
  tooltip: {
    trigger: 'axis',
    axisPointer: { type: 'shadow' },
    valueFormatter: (value: unknown) => formatHours(Number(value)),
  },
  legend: { top: 0, textStyle: { fontSize: 12 } },
  grid: { left: 8, right: 20, top: 32, bottom: 8, containLabel: true },
  xAxis: { type: 'value', axisLabel: { formatter: (value: number) => formatHours(value) } },
  yAxis: {
    type: 'category',
    inverse: true,
    data: customerBars.value.map((row) => row.customer_name),
    axisLabel: { width: 120, overflow: 'truncate', fontSize: 11 },
  },
  series: [
    { name: '去程', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.travel_out },
      data: customerBars.value.map((row) => row.travel_out_seconds) },
    { name: '等待', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.wait },
      data: customerBars.value.map((row) => row.wait_seconds) },
    { name: '现场', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.work },
      data: customerBars.value.map((row) => row.work_seconds) },
    { name: '返程', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.travel_back },
      data: customerBars.value.map((row) => row.travel_back_seconds) },
  ],
}))
useEcharts(customerRef, () => customerOption.value, { show: () => customerBars.value.length > 0 })

const monthOption = computed(() => ({
  tooltip: {
    trigger: 'axis',
    axisPointer: { type: 'shadow' },
    valueFormatter: (value: unknown) => formatHours(Number(value)),
  },
  legend: { top: 0, textStyle: { fontSize: 12 } },
  grid: { left: 8, right: 20, top: 32, bottom: 8, containLabel: true },
  xAxis: { type: 'category', data: monthRows.value.map((row) => row.month) },
  yAxis: { type: 'value', axisLabel: { formatter: (value: number) => formatHours(value) } },
  series: [
    { name: '去程', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.travel_out },
      data: monthRows.value.map((row) => row.travel_out_seconds) },
    { name: '等待', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.wait },
      data: monthRows.value.map((row) => row.wait_seconds) },
    { name: '现场', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.work },
      data: monthRows.value.map((row) => row.work_seconds) },
    { name: '返程', type: 'bar', stack: 'total', itemStyle: { color: phaseColors.value.travel_back },
      data: monthRows.value.map((row) => row.travel_back_seconds) },
  ],
}))
useEcharts(monthRef, () => monthOption.value, { show: () => monthRows.value.length > 0 })

interface GanttItem {
  value: [number, number, number]
  itemStyle: { color: string }
  tooltip: string
}

function toMillis(text: string) {
  if (!text) return null
  const parsed = new Date(text.replace(' ', 'T')).getTime()
  return Number.isNaN(parsed) ? null : parsed
}

function renderGanttItem(params: any, api: any) {
  const categoryIndex = api.value(0)
  const start = api.coord([api.value(1), categoryIndex])
  const end = api.coord([api.value(2), categoryIndex])
  const size = api.size ? api.size([0, 1]) : [0, 18]
  const height = Math.max((size?.[1] || 18) * 0.6, 6)
  const rect = echarts.graphic.clipRectByRect(
    { x: start[0], y: start[1] - height / 2, width: Math.max(end[0] - start[0], 2), height },
    {
      x: params.coordSys.x, y: params.coordSys.y,
      width: params.coordSys.width, height: params.coordSys.height,
    },
  )
  if (!rect) return null
  return { type: 'rect', shape: rect, style: api.style() }
}

const ganttData = computed(() => {
  const tasks = (dataset.value?.tasks || []).slice(0, GANTT_LIMIT)
  const categories: string[] = []
  const items: GanttItem[] = []
  tasks.forEach((task, index) => {
    categories.push(`${task.customer_name}｜${task.title}`)
    const phaseSegments: Array<[string, string, string, string]> = [
      ['去程', task.departed_at, task.arrived_at, phaseColors.value.travel_out],
      ['等待', task.arrived_at, task.actual_start, phaseColors.value.wait],
      ['现场', task.actual_start, task.field_ended_at, phaseColors.value.work],
      ['返程', task.field_ended_at, task.returned_at, phaseColors.value.travel_back],
    ]
    let drawn = false
    for (const [label, from, to, color] of phaseSegments) {
      const startMs = toMillis(from)
      const endMs = toMillis(to)
      if (startMs === null || endMs === null || endMs <= startMs) continue
      drawn = true
      items.push({
        value: [index, startMs, endMs],
        itemStyle: { color },
        tooltip: `${task.title}\n${label}：${from} → ${to}`,
      })
    }
    if (!drawn) {
      const startMs = toMillis(task.start_at)
      const endMs = toMillis(task.end_at)
      if (startMs !== null && endMs !== null && endMs >= startMs) {
        items.push({
          value: [index, startMs, endMs],
          itemStyle: { color: phaseColors.value.fallback },
          tooltip: `${task.title}\n历史估算（无阶段打点）：${task.start_at} → ${task.end_at}`,
        })
      }
    }
  })
  return { categories, items }
})
const ganttItems = computed(() => ganttData.value.items)
const ganttTruncated = computed(() => (dataset.value?.tasks || []).length > GANTT_LIMIT)
const ganttHeight = computed(() => Math.min(Math.max(ganttData.value.categories.length * 24 + 60, 240), 720))
const ganttOption = computed(() => {
  const starts = ganttItems.value.map((item) => item.value[1])
  const ends = ganttItems.value.map((item) => item.value[2])
  return {
    tooltip: { trigger: 'item', formatter: (params: any) => params.data?.tooltip || '' },
    grid: { left: 8, right: 24, top: 8, bottom: 24, containLabel: true },
    xAxis: {
      type: 'time',
      min: starts.length ? Math.min(...starts) : undefined,
      max: ends.length ? Math.max(...ends) : undefined,
      axisLabel: { fontSize: 11 },
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: ganttData.value.categories,
      axisLabel: { width: 160, overflow: 'truncate', fontSize: 11 },
    },
    series: [{
      type: 'custom',
      renderItem: renderGanttItem,
      encode: { x: [1, 2], y: 0 },
      data: ganttItems.value,
    }],
  }
})
useEcharts(ganttRef, () => ganttOption.value, { show: () => ganttItems.value.length > 0 })

const metadataFields = ref<Awaited<ReturnType<typeof fetchEntityMeta>>>()
const detailColumns = computed<DataColumn[]>(() => mergeFieldMeta([
  { key: 'title', label: '任务', minWidth: 180, asTitle: true },
  { key: 'customer_name', label: '客户', width: 130 },
  { key: 'engineer_name', label: '工程师', width: 100 },
  { key: 'status', label: '状态', width: 90, type: 'tag',
    tagMap: TASK_STATUS_TAG as Record<string, 'primary' | 'success' | 'warning' | 'danger' | 'info'> },
  { key: 'start_at', label: '开始时间', width: 140, defaultVisible: true },
  { key: 'departed_at', label: '出发时间', width: 140, defaultVisible: false },
  { key: 'arrived_at', label: '到达时间', width: 140, defaultVisible: false },
  { key: 'actual_start', label: '开始实施', width: 140, defaultVisible: false },
  { key: 'field_ended_at', label: '现场结束', width: 140, defaultVisible: false },
  { key: 'returned_at', label: '返程结束', width: 140, defaultVisible: false },
  { key: 'total_text', label: '总跨度', width: 110 },
  { key: 'person_days', label: '人天', width: 80 },
  { key: 'flags', label: '标记', width: 150, type: 'custom',
    render: (row) => rowFlags(row as unknown as WorktimeTask) },
], metadataFields.value?.profiles?.detail || []))

function rowFlags(row: WorktimeTask) {
  const flags: string[] = []
  if (row.is_running) flags.push('进行中')
  if (row.historical_estimate) flags.push('历史估算')
  if (row.missing_phases?.length) flags.push(`缺：${row.missing_phases.join('、')}`)
  return flags.join('；')
}

function fetchDetailRows(params: Record<string, any>): Promise<PageResult<WorktimeTask>> {
  const page = Number(params.page || 1)
  const pageSize = Number(params.page_size || 20)
  const rows = dataset.value?.tasks || []
  const start = (page - 1) * pageSize
  return Promise.resolve({
    items: rows.slice(start, start + pageSize),
    total: rows.length,
    page,
    page_size: pageSize,
  })
}

onMounted(() => {
  void reload()
  fetchEntityMeta('inspection_task').then((meta) => { metadataFields.value = meta })
})
</script>

<style scoped>
.worktime-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.page-header h2 {
  margin: 0;
  font-size: 18px;
}
.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.filter-card :deep(.el-card__body) {
  padding: 12px;
}
.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.filter-item {
  width: 160px;
}
.stat-row {
  row-gap: 12px;
}
.stat-card :deep(.el-card__body) {
  padding: 12px;
}
.stat-label {
  font-size: 12px;
  color: var(--itsm-text-muted);
}
.stat-value {
  font-size: 20px;
  font-weight: 600;
  margin-top: 4px;
}
.chart-card :deep(.el-card__body) {
  padding: 8px 12px 12px;
}
.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.hint {
  font-size: 12px;
  color: var(--el-color-warning);
}
.chart {
  width: 100%;
  height: 320px;
}
.gantt-scroll {
  overflow-x: auto;
}
.gantt-chart {
  min-width: 720px;
  width: 100%;
}
.mobile-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--itsm-text-muted);
}
.share-wrap {
  margin-top: 8px;
}
.share-bar {
  display: flex;
  height: 10px;
  border-radius: 5px;
  overflow: hidden;
  background: var(--el-fill-color-light);
}
.share-seg {
  display: block;
  height: 100%;
}
.share-legend {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 6px;
  font-size: 12px;
  color: var(--itsm-text-muted);
}
.legend-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 4px;
}
.table-card :deep(.el-card__body) {
  padding: 0;
}
@media (max-width: 767px) {
  .range-picker {
    width: 100%;
  }
  .chart {
    height: 260px;
  }
}
</style>
