<template>
  <div class="task-period-filter" role="group" aria-label="任务时间筛选">
    <el-dropdown split-button size="small" :type="modelValue.mode === 'year' ? 'primary' : 'default'"
      trigger="click" :max-height="260" title="点击查看全年，箭头选择年份"
      @click="setMode('year')" @command="select('year', $event)">
      {{ modelValue.year }}年
      <template #dropdown>
        <el-dropdown-menu class="task-period-menu" @focus.self="scrollToSelection">
          <el-dropdown-item v-for="year in years" :key="year" :command="year"
            :class="{ 'period-option-selected': year === modelValue.year }">{{ year }}年</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <el-dropdown split-button size="small" :type="modelValue.mode === 'month' ? 'primary' : 'default'"
      trigger="click" :max-height="260" title="点击查看此月，箭头选择月份"
      @click="setMode('month')" @command="select('month', $event)">
      {{ modelValue.month }}月
      <template #dropdown>
        <el-dropdown-menu class="task-period-menu" @focus.self="scrollToSelection">
          <el-dropdown-item v-for="month in 12" :key="month" :command="month"
            :class="{ 'period-option-selected': month === modelValue.month }">{{ month }}月</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <el-dropdown split-button size="small" :type="modelValue.mode === 'quarter' ? 'primary' : 'default'"
      trigger="click" :max-height="260" title="点击查看此季度，箭头选择季度"
      @click="setMode('quarter')" @command="select('quarter', $event)">
      {{ quarterOptions[modelValue.quarter - 1]?.label }}
      <template #dropdown>
        <el-dropdown-menu class="task-period-menu">
          <el-dropdown-item v-for="quarter in quarterOptions" :key="quarter.value" :command="quarter.value"
            :class="{ 'period-option-selected': quarter.value === modelValue.quarter }">{{ quarter.label }}</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <el-button size="small" :type="modelValue.mode === 'all' ? 'primary' : 'default'" @click="setMode('all')">全部</el-button>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { currentTaskPeriod, quarterOptions, selectTaskPeriod, type PeriodMode, type TaskPeriod } from './periods'

const props = defineProps<{ modelValue: TaskPeriod }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: TaskPeriod): void }>()
const currentYear = currentTaskPeriod().year
// Covers past and future operations; keyboard users can also navigate the year menu.
const years = computed(() => {
  const first = Math.min(2000, props.modelValue.year)
  const last = Math.max(currentYear + 10, props.modelValue.year)
  return Array.from({ length: last - first + 1 }, (_, index) => first + index)
})
function setMode(mode: PeriodMode) {
  emit('update:modelValue', { ...props.modelValue, mode })
}
function select(unit: 'year' | 'month' | 'quarter', value: number) {
  emit('update:modelValue', selectTaskPeriod(props.modelValue, unit, value))
}
function scrollToSelection(event: FocusEvent) {
  const selected = (event.currentTarget as HTMLElement).querySelector<HTMLElement>('.period-option-selected')
  const viewport = selected?.closest<HTMLElement>('.el-scrollbar__wrap')
  if (selected && viewport) {
    viewport.scrollTop += selected.getBoundingClientRect().top - viewport.getBoundingClientRect().top
      - (viewport.clientHeight - selected.offsetHeight) / 2
  }
}
</script>

<style scoped>
.task-period-filter { display: flex; align-items: center; gap: 6px; }
.task-period-filter > .el-button { margin-left: 0; }
.task-period-filter :deep(.el-dropdown__caret-button) { padding-inline: 6px; }
.task-period-filter :deep(.el-button-group > .el-button:first-child) { min-width: 64px; }
.period-option-selected { color: var(--el-color-primary); font-weight: 600; }
@media (max-width: 767px) {
  .task-period-filter { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); width: 100%; }
  .task-period-filter :deep(.el-button-group) { display: flex; width: 100%; }
  .task-period-filter :deep(.el-button-group > .el-button:first-child) { flex: 1; }
  .task-period-filter :deep(.el-button) { min-height: 40px; }
  .task-period-filter :deep(.el-dropdown__caret-button) { min-width: 40px; }
  .task-period-menu :deep(.el-dropdown-menu__item) { min-width: 96px; min-height: 40px; font-size: 14px; }
}
</style>
