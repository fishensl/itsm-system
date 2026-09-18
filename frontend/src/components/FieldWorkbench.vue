<template>
  <section class="field-workbench" aria-label="我的现场任务">
    <header><h3>我的现场任务</h3><el-button :loading="loading" @click="load">刷新</el-button></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-loading="loading" class="field-cards">
      <article v-for="task in visibleTasks" :key="task.id" class="field-card">
        <h4>{{ task.title }}</h4>
        <p>{{ task.customer_name }} · {{ task.status }}</p>
        <ExecutionClock v-if="task.execution" :execution="task.execution" kind="task" :entity-id="task.id" @changed="load" />
        <details><summary>任务级历史记录</summary><p>实施：{{ task.actual_start || '未开始' }} 至 {{ task.actual_end || '待提交' }}</p><p>历史任务人天：{{ task.actual_effort ?? '待核定' }}</p></details>
        <div class="field-actions">
          <el-button v-if="canUpload(task)" @click="materials?.openMaterials(task)">{{ task.assignee_id === user.user?.id || user.user?.role === 'admin' ? '配置 / 报告提交' : '贡献任务资料' }}</el-button>
          <el-button v-if="user.hasPerm('inspection:view') && task.actual_start" @click="materials?.openMaterials(task, true)">材料 / 审核记录</el-button>
        </div>
      </article>
      <article v-for="ticket in visibleTickets" :key="`ticket-${ticket.id}`" class="field-card">
        <h4>工单 · {{ ticket.title }}</h4><p>{{ ticket.customer_name }} · {{ ticket.status }}</p>
        <ExecutionClock :execution="ticket.execution" kind="ticket" :entity-id="ticket.id" @changed="load" />
        <el-button v-if="ticket.status === TICKET_STATUS.PROCESSING" @click="ticketMaterials?.openMaterials(ticket.id)">上传报告 / 提交审核</el-button>
      </article>
    </div>
    <p v-if="!loading && !tasks.length && !tickets.length && !error" class="compact-empty">暂无现场任务</p>
    <p v-else-if="!loading && !visibleTasks.length && !visibleTickets.length && !error" class="compact-empty">本页暂无正在实施或待返程的任务</p>
    <el-button v-if="otherCount" class="expand-tasks" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起其余任务' : `展开本页其余任务（${otherCount}）` }}</el-button>
    <el-pagination v-if="total > 12" v-model:current-page="page" :page-size="12" :total="total" layout="prev, pager, next" @current-change="load" />
    <TaskMaterials class="materials-host" ref="materials" materials-only @materials-saved="load" />
    <TicketMaterials class="materials-host" ref="ticketMaterials" materials-only @materials-saved="load" />
  </section>
</template>
<script setup lang="ts">
import { computed, ref, onMounted, defineAsyncComponent } from 'vue'
import request from '@/utils/request'
import { useUserStore } from '@/stores/user'
import ExecutionClock, { type PersonalExecution } from './ExecutionClock.vue'
import { TASK_STATUS, TICKET_STATUS } from '@/utils/status'
import { type TaskScheduleItem, type TaskPhaseCode } from '@/api/taskSchedule'
const TaskMaterials = defineAsyncComponent(() => import('@/views/taskSchedule/index.vue'))
const TicketMaterials = defineAsyncComponent(() => import('@/views/tickets/index.vue'))
const ticketMaterials = ref<{ openMaterials(id: number): Promise<void> }>()
type FieldTask = Omit<TaskScheduleItem, 'overdue'> & { next_action: TaskPhaseCode | null; execution: PersonalExecution }
type FieldTicket = { id: number; title: string; status: string; customer_name: string; execution: PersonalExecution }
const tickets = ref<FieldTicket[]>([])
export type Effort = { period: string; person_days: number | null; task_person_days: number | null; open_segments: number; pending_segments: number; overlap_seconds: number }
const emit = defineEmits<{ (e: 'effort-loaded', value: Effort | null): void }>()
const expanded = ref(false)
const active = (item: { execution: PersonalExecution }) => Boolean(item.execution?.id && item.execution.next_action)
const visibleTasks = computed(() => expanded.value ? tasks.value : tasks.value.filter(active))
const visibleTickets = computed(() => expanded.value ? tickets.value : tickets.value.filter(active))
const otherCount = computed(() => tasks.value.filter(t => !active(t)).length + tickets.value.filter(t => !active(t)).length)
const tasks = ref<FieldTask[]>([]), total = ref(0), page = ref(1), loading = ref(false), error = ref('')
const materials = ref<{ openMaterials(task: Omit<TaskScheduleItem, 'overdue'>, history?: boolean): Promise<void> }>()
const user = useUserStore()
function canUpload(task: FieldTask) {
  return user.hasPerm('inspection:edit') && task.actual_start && (task.assignee_id === user.user?.id || user.user?.role === 'admin' || task.status === TASK_STATUS.RUNNING || task.status === TASK_STATUS.RETURNED)
}
async function load() {
  loading.value = true; error.value = ''
  try { const r = await request<{ items: FieldTask[]; total: number; ticket_items: FieldTicket[]; ticket_total: number; personal_effort: Effort }>({ url: '/api/dashboard/field-tasks', params: { page: page.value } }); tasks.value = r.items; tickets.value = r.ticket_items || []; emit('effort-loaded', r.personal_effort || null); total.value = Math.max(r.total, r.ticket_total || 0) }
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
