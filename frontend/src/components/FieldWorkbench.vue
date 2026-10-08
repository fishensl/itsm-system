<template>
  <section class="field-workbench" aria-label="我的现场任务">
    <header><h3>我的现场任务</h3><el-button :loading="loading" @click="load">刷新</el-button></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <nav class="field-filters" aria-label="现场任务筛选">
      <el-button :type="view === 'current' ? 'primary' : 'default'" @click="changeView('current')">当前待办（{{ currentCount }}）</el-button>
      <el-button :type="view === 'future' ? 'primary' : 'default'" @click="changeView('future')">可出发任务（{{ counts.future || 0 }}）</el-button>
      <el-button :type="view === 'all' ? 'primary' : 'default'" @click="changeView('all')">查看全部（{{ allTotal }}）</el-button>
    </nav>
    <div v-loading="loading" class="field-cards">
      <article v-for="item in entries" :key="`${item.kind}-${item.id}`" class="field-card">
        <h4>{{ item.kind === 'ticket' ? '工单 · ' : '' }}{{ item.title }}</h4>
        <p>{{ item.customer_name }} · {{ item.kind === 'task' ? taskStatusLabel(item.status) : item.status }}</p>
        <p>计划实施：{{ item.scheduled_start || '未设置' }}{{ item.scheduled_end ? ` 至 ${item.scheduled_end}` : '' }}</p>
        <ExecutionClock :execution="item.execution" :kind="item.kind" :entity-id="item.id" @changed="load" />
        <details v-if="item.kind === 'task' && item.execution.source !== 'personal'"><summary>任务级历史 / 阶段核对</summary><TaskTimeline :task="item" @changed="load" /></details>
        <div class="field-actions">
          <el-button v-if="item.execution.can_upload" @click="openMaterials(item)">{{ item.execution.can_submit ? '配置 / 报告提交' : '贡献任务资料' }}</el-button>
          <el-button v-if="item.kind === 'task' && user.hasPerm('inspection:view') && item.actual_start" @click="materials?.openMaterials(item, true)">材料 / 审核记录</el-button>
        </div>
      </article>
    </div>
    <p v-if="!loading && !entries.length && !error" class="compact-empty">当前范围暂无任务，可切换“可出发任务”或“查看全部”。</p>
    <el-pagination v-if="total > 12" v-model:current-page="page" :page-size="12" :total="total" layout="prev, pager, next" @current-change="load" />
    <TaskMaterials class="materials-host" ref="materials" materials-only @materials-saved="load" />
    <TicketMaterials class="materials-host" ref="ticketMaterials" materials-only @materials-saved="load" />
  </section>
</template>
<script setup lang="ts">
import { computed, ref, onMounted, defineAsyncComponent } from 'vue'
import request from '@/utils/request'
import { taskStatusLabel } from '@/utils/status'
import { useUserStore } from '@/stores/user'
import ExecutionClock, { type PersonalExecution } from './ExecutionClock.vue'
import TaskTimeline from '@/views/taskSchedule/TaskTimeline.vue'
import { type TaskScheduleItem } from '@/api/taskSchedule'
const TaskMaterials = defineAsyncComponent(() => import('@/views/taskSchedule/index.vue'))
const TicketMaterials = defineAsyncComponent(() => import('@/views/tickets/index.vue'))
const ticketMaterials = ref<{ openMaterials(id: number): Promise<void> }>()
type FieldEntry = TaskScheduleItem & { kind: 'task' | 'ticket'; execution: PersonalExecution }
export type Effort = { period: string; person_days: number | null; task_person_days: number | null; open_segments: number; pending_segments: number; overlap_seconds: number }
const emit = defineEmits<{ (e: 'effort-loaded', value: Effort | null): void }>()
const entries = ref<FieldEntry[]>([]), total = ref(0), allTotal = ref(0), page = ref(1), loading = ref(false), error = ref('')
const counts = ref<Record<string, number>>({}), view = ref('current')
const currentCount = computed(() => ['active', 'ready', 'materials', 'attention'].reduce((n, k) => n + (counts.value[k] || 0), 0))
const materials = ref<{ openMaterials(task: Omit<TaskScheduleItem, 'overdue'>, history?: boolean): Promise<void> }>()
const user = useUserStore()
function changeView(value: string) { view.value = value; page.value = 1; load() }
function openMaterials(item: FieldEntry) {
  if (item.kind === 'ticket') ticketMaterials.value?.openMaterials(item.id)
  else materials.value?.openMaterials(item)
}
async function load() {
  loading.value = true; error.value = ''
  try {
    const r = await request<{ entries: FieldEntry[]; total: number; all_total: number; page: number; counts: Record<string, number>; personal_effort: Effort }>({ url: '/api/dashboard/field-tasks', params: { page: page.value, view: view.value } })
    entries.value = r.entries; total.value = r.total; allTotal.value = r.all_total; counts.value = r.counts; page.value = r.page
    emit('effort-loaded', r.personal_effort || null)
  }
  catch (e) { error.value = (e as Error).message; emit('effort-loaded', null) }
  finally { loading.value = false }
}
onMounted(load)
</script>
<style scoped>
.field-workbench :deep(.materials-host) { padding: 0; margin: 0; }
.field-workbench { margin-block: 12px 16px; padding: 16px; border: 1px solid var(--itsm-border); border-radius: 8px; background: var(--itsm-card-bg); }
h3 { margin: 0; font-size: 14px; }
header { margin-bottom: 12px; }
.compact-empty { margin: 8px 0; font-size: 13px; }
.field-filters { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.field-filters :deep(.el-button) { margin-left: 0; min-height: 44px; }
.expand-tasks { margin-top: 12px; min-height: 44px; }
header { display: flex; justify-content: space-between; align-items: center; }
.field-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 340px), 1fr)); gap: 12px; }
.field-card { border: 1px solid var(--el-border-color); border-radius: 8px; padding: 16px; background: var(--el-bg-color); min-width: 0; }
h4 { margin: 0 0 8px; overflow-wrap: anywhere; } p { color: var(--el-text-color-secondary); }
.field-stage { font-weight: 600; } .field-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.field-card :deep(.el-button) { min-height: 44px; margin-left: 0; }
dl { display: grid; grid-template-columns: auto 1fr; gap: 8px; } dd { margin: 0; }
summary { cursor: pointer; min-height: 32px; }
.work-mode { display: grid; gap: 8px; }.work-mode .el-button { min-height: 44px; }
</style>
