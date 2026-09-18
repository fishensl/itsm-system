<template>
  <section class="field-workbench" aria-label="我的现场任务">
    <header><h3>我的现场任务</h3><el-button :loading="loading" @click="load">刷新</el-button></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-if="effort" class="effort-summary">
      <strong>{{ effort.period }} 本人已记录投入</strong>
      <p>个人跨任务去重：{{ effort.person_days ?? '待记录' }} 人天 · 分任务累计：{{ effort.task_person_days ?? '待记录' }} 人天</p>
      <p>仅含已结束的同日实施，扣除工单挂起；不含路程及旧任务估算。</p>
      <p v-if="effort.open_segments || effort.pending_segments">未结束 {{ effort.open_segments }} 段 · 跨日待核定 {{ effort.pending_segments }} 段</p>
      <p v-if="effort.overlap_seconds">跨任务重叠 {{ Math.round(effort.overlap_seconds / 60) }} 分钟，已去重，需核对记录。</p>
    </div>
    <div v-loading="loading" class="field-cards">
      <article v-for="task in tasks" :key="task.id" class="field-card">
        <h4>{{ task.title }}</h4>
        <p>{{ task.customer_name }} · {{ task.status }}</p>
        <ExecutionClock v-if="task.execution" :execution="task.execution" kind="task" :entity-id="task.id" @changed="load" />
        <details><summary>任务级历史记录</summary><p>实施：{{ task.actual_start || '未开始' }} 至 {{ task.actual_end || '待提交' }}</p><p>历史任务人天：{{ task.actual_effort ?? '待核定' }}</p></details>
        <div class="field-actions">
          <el-button v-if="canUpload(task)" @click="materials?.openMaterials(task)">{{ task.assignee_id === user.user?.id || user.user?.role === 'admin' ? '配置 / 报告提交' : '贡献任务资料' }}</el-button>
          <el-button v-if="user.hasPerm('inspection:view') && task.actual_start" @click="materials?.openMaterials(task, true)">材料 / 审核记录</el-button>
        </div>
      </article>
      <article v-for="ticket in tickets" :key="`ticket-${ticket.id}`" class="field-card">
        <h4>工单 · {{ ticket.title }}</h4><p>{{ ticket.customer_name }} · {{ ticket.status }}</p>
        <ExecutionClock :execution="ticket.execution" kind="ticket" :entity-id="ticket.id" @changed="load" />
        <el-button v-if="ticket.status === TICKET_STATUS.PROCESSING" @click="ticketMaterials?.openMaterials(ticket.id)">上传报告 / 提交审核</el-button>
      </article>
    </div>
    <el-empty v-if="!loading && !tasks.length && !tickets.length && !error" description="暂无现场任务" :image-size="48" />
    <el-pagination v-if="total > 12" v-model:current-page="page" :page-size="12" :total="total" layout="prev, pager, next" @current-change="load" />
    <TaskMaterials ref="materials" materials-only @materials-saved="load" />
    <TicketMaterials ref="ticketMaterials" materials-only @materials-saved="load" />
  </section>
</template>
<script setup lang="ts">
import { ref, onMounted, defineAsyncComponent } from 'vue'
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
type Effort = { period: string; person_days: number | null; task_person_days: number | null; open_segments: number; pending_segments: number; overlap_seconds: number }
const effort = ref<Effort | null>(null)
const tasks = ref<FieldTask[]>([]), total = ref(0), page = ref(1), loading = ref(false), error = ref('')
const materials = ref<{ openMaterials(task: Omit<TaskScheduleItem, 'overdue'>, history?: boolean): Promise<void> }>()
const user = useUserStore()
function canUpload(task: FieldTask) {
  return user.hasPerm('inspection:edit') && task.actual_start && (task.assignee_id === user.user?.id || user.user?.role === 'admin' || task.status === TASK_STATUS.RUNNING || task.status === TASK_STATUS.RETURNED)
}
async function load() {
  loading.value = true; error.value = ''
  try { const r = await request<{ items: FieldTask[]; total: number; ticket_items: FieldTicket[]; ticket_total: number; personal_effort: Effort }>({ url: '/api/dashboard/field-tasks', params: { page: page.value } }); tasks.value = r.items; tickets.value = r.ticket_items || []; effort.value = r.personal_effort; total.value = Math.max(r.total, r.ticket_total || 0) }
  catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
onMounted(load)
</script>
<style scoped>
.field-workbench { margin-bottom: 16px; }
.effort-summary { padding: 12px; margin-block: 12px; border: 1px solid var(--el-border-color); border-radius: 8px; }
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
