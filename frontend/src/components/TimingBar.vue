<template>
  <div v-if="parts.length" class="timing-bar">
    <div class="timing-bar-track">
      <span v-for="part in parts" :key="part.key" class="timing-bar-part"
        :class="{ 'is-running': part.running }"
        :style="{ flexGrow: part.seconds, background: part.color }"
        :title="`${part.label}：${formatDuration(part.seconds)}`" />
    </div>
    <div class="timing-bar-legend">
      <span v-for="part in parts" :key="part.key" class="timing-bar-legend-item">
        <i class="timing-bar-dot" :style="{ background: part.color }" />
        {{ part.label }} {{ formatDuration(part.seconds) }}
        <em v-if="part.percent !== null">（{{ part.percent }}%）</em>
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { TASK_STATUS } from '@/utils/status'

export interface TimingSegments {
  travel_out_seconds?: number | null
  wait_seconds?: number | null
  work_seconds?: number | null
  travel_back_seconds?: number | null
}

interface BarPart {
  key: string
  label: string
  seconds: number
  color: string
  percent: string | null
  running?: boolean
}

const props = defineProps<{
  segments?: TimingSegments | null
  status?: string
  actualStart?: string
  actualEnd?: string
}>()

const COLORS = {
  travel_out: 'var(--el-color-primary)',
  wait: 'var(--el-color-warning)',
  work: 'var(--el-color-success)',
  travel_back: 'var(--el-color-info)',
  fallback: 'var(--el-text-color-placeholder)',
}

function toMillis(text?: string) {
  if (!text) return null
  const parsed = new Date(text.replace(' ', 'T')).getTime()
  return Number.isNaN(parsed) ? null : parsed
}

// 后端已按段返回实际秒数（去程/等待/现场/返程），这里只做比例展示，不做二次折算。
const parts = computed<BarPart[]>(() => {
  const segments = props.segments || {}
  const list: Omit<BarPart, 'percent'>[] = []
  const push = (key: string, label: string, seconds: number | null | undefined, color: string) => {
    if (seconds && seconds > 0) list.push({ key, label, seconds: Math.round(seconds), color })
  }
  push('travel_out', '去程', segments.travel_out_seconds, COLORS.travel_out)
  push('wait', '等待', segments.wait_seconds, COLORS.wait)
  push('work', '现场', segments.work_seconds, COLORS.work)

  // 执行中且未打"现场结束"：现场段延伸到当前时间。
  const startMs = toMillis(props.actualStart)
  if (props.status === TASK_STATUS.RUNNING && startMs && !segments.work_seconds) {
    const runningSeconds = Math.floor((Date.now() - startMs) / 1000)
    if (runningSeconds > 0) {
      list.push({
        key: 'work_running', label: '现场（进行中）', seconds: runningSeconds,
        color: COLORS.work, running: true,
      })
    }
  }
  push('travel_back', '返程', segments.travel_back_seconds, COLORS.travel_back)

  // 完全无阶段打点：用实施开始/结束画灰色"未打点"条兜底。
  if (!list.length && startMs) {
    const endMs = toMillis(props.actualEnd)
    const end = endMs ?? (props.status === TASK_STATUS.RUNNING ? Date.now() : null)
    if (end && end > startMs) {
      list.push({
        key: 'fallback', label: '未打点', seconds: Math.floor((end - startMs) / 1000),
        color: COLORS.fallback,
      })
    }
  }

  const total = list.reduce((sum, part) => sum + part.seconds, 0)
  return list.map((part) => ({
    ...part,
    percent: total ? (part.seconds / total * 100).toFixed(1) : null,
  }))
})

function formatDuration(seconds: number) {
  const value = Math.max(Math.round(seconds), 0)
  if (value < 60) return '<1分钟'
  const minutes = Math.floor(value / 60)
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  if (hours && rest) return `${hours}小时${rest}分钟`
  if (hours) return `${hours}小时`
  return `${rest}分钟`
}
</script>

<style scoped>
.timing-bar {
  width: 100%;
}
.timing-bar-track {
  display: flex;
  height: 12px;
  border-radius: 6px;
  overflow: hidden;
  background: var(--el-fill-color-light);
}
.timing-bar-part {
  flex-basis: 0;
  flex-shrink: 1;
  min-width: 2px;
}
.timing-bar-part.is-running {
  animation: timing-bar-pulse 1.6s ease-in-out infinite;
}
@keyframes timing-bar-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.45; }
}
.timing-bar-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--itsm-text-muted);
}
.timing-bar-legend-item {
  white-space: nowrap;
}
.timing-bar-legend-item em {
  font-style: normal;
  opacity: 0.8;
}
.timing-bar-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 4px;
}
@media (max-width: 767px) {
  .timing-bar-track {
    height: 14px;
  }
}
</style>
