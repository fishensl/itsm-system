<template>
  <div class="task-timeline">
    <TimingBar :segments="task.segments" :status="task.status"
      :actual-start="task.actual_start" :actual-end="task.actual_end" />

    <div v-for="node in nodes" :key="node.key" class="tl-node" :class="{ 'tl-done': !!node.value }">
      <span class="tl-dot" />
      <span class="tl-label">{{ node.label }}</span>
      <template v-if="node.phase && editingPhase === node.phase">
        <el-date-picker v-model="editingValue" type="datetime" size="small"
          value-format="YYYY-MM-DDTHH:mm" format="YYYY-MM-DD HH:mm"
          placeholder="选择时间" class="tl-picker" />
        <el-input v-model="editingReason" placeholder="补录/修订原因" maxlength="300" class="tl-reason" />
        <el-button size="small" type="primary" class="tl-btn"
          :loading="savingPhase === node.phase" @click="submitEdit(node)">确定</el-button>
        <el-button size="small" class="tl-btn" @click="cancelEdit">取消</el-button>
      </template>
      <template v-else>
        <span class="tl-time" :class="{ 'tl-missing': !node.value }">
          {{ node.phase && task.not_applicable_phases?.includes(node.phase) ? '不适用' : node.value || '未记录' }}
        </span>
        <template v-if="node.phase && canPunch && !task.not_applicable_phases?.includes(node.phase)">
          <el-button v-if="!node.value && task.next_action === node.phase" size="small" class="tl-btn" :loading="savingPhase === node.phase"
            @click="punchNow(node)">现在</el-button>
          <el-button v-if="canCorrect && node.phase !== 'start'" size="small" text class="tl-btn"
            @click="startEdit(node)">{{ node.value ? '修改' : '补录' }}</el-button>
        </template>
      </template>
    </div>

    <div class="tl-summary">
      <span class="tl-total">总跨度 {{ segments.total_text || '-' }}</span>
      <span class="tl-effort">{{ task.actual_effort == null ? '人天待核定' : `${task.actual_effort} 人天` }}</span>
    </div>
    <div v-if="pendingPhases" class="tl-hint">待补阶段：{{ pendingPhases }}</div>
    <el-button v-if="canPunch" text class="history-button" :loading="historyLoading" @click="loadHistory(1)">打卡与修订记录</el-button>
    <el-dialog v-model="historyOpen" title="打卡与修订记录" width="min(680px, 94vw)" append-to-body>
      <p>以下时间均为北京时间；历史未记录的操作不补造。</p>
      <article v-for="event in history" :key="event.id" class="phase-history-row">
        <strong>{{ phaseLabel(event.phase) }} · {{ event.actor_name }}</strong>
        <div>{{ event.previous_at?.replace('T', ' ') || '未记录' }} → {{ event.occurred_at?.replace('T', ' ') || '已清除' }}</div>
        <div>{{ event.source === 'correction' ? '补录/修订' : '即时打卡' }} · 记录于 {{ event.recorded_at.replace('T', ' ') }}</div>
        <p v-if="event.reason">原因：{{ event.reason }}</p>
      </article>
      <el-empty v-if="!history.length" description="暂无阶段事件记录" />
      <el-pagination v-if="historyTotal > 30" :current-page="historyPage" :page-size="30" :total="historyTotal" layout="prev, pager, next" @current-change="loadHistory" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import TimingBar from '@/components/TimingBar.vue'
import { useUiStore } from '@/stores/ui'
import { useUserStore } from '@/stores/user'
import {
  punchTaskPhase,
  fetchPhaseHistory,
  type TaskPhaseEvent,
  type TaskPhaseCode,
  type TaskScheduleItem,
  type TaskTimingSegments,
} from '@/api/taskSchedule'

interface TimelineNode {
  key: string
  phase: TaskPhaseCode | null
  label: string
  value: string
}

const EMPTY_SEGMENTS: TaskTimingSegments = {
  travel_out_seconds: null, travel_out_text: '',
  wait_seconds: null, wait_text: '',
  work_seconds: null, work_text: '',
  travel_back_seconds: null, travel_back_text: '',
  total_seconds: null, total_text: '',
}

const props = defineProps<{ task: TaskScheduleItem }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const ui = useUiStore()
const user = useUserStore()

const canPunch = computed(() => user.hasPerm('task:schedule') || user.hasPerm('task:phase:record'))
const canCorrect = computed(() => user.hasPerm('task:schedule') && (user.isSupervisor || user.user?.role === 'admin' || user.user?.roles?.includes('admin')))
const segments = computed<TaskTimingSegments>(() => props.task.segments || EMPTY_SEGMENTS)
const pendingPhases = computed(() => (props.task.missing_phases || []).filter(label => !props.task.not_applicable_phases?.length || !['出发', '到达现场', '返程结束'].includes(label)).join('、'))
const nodes = computed<TimelineNode[]>(() => [
  { key: 'depart', phase: 'depart', label: '出发', value: props.task.departed_at },
  { key: 'arrive', phase: 'arrive', label: '到达现场', value: props.task.arrived_at },
  { key: 'start', phase: 'start', label: '开始实施', value: props.task.actual_start },
  { key: 'field_end', phase: 'field_end', label: '现场结束', value: props.task.field_ended_at },
  { key: 'return', phase: 'return', label: '返程结束', value: props.task.returned_at },
])

const editingPhase = ref<TaskPhaseCode | ''>('')
const editingValue = ref('')
const editingReason = ref('')
const savingPhase = ref<TaskPhaseCode | ''>('')
const historyOpen = ref(false), historyLoading = ref(false)
const history = ref<TaskPhaseEvent[]>([]), historyTotal = ref(0), historyPage = ref(1)
function phaseLabel(phase: string) { return nodes.value.find(node => node.phase === phase)?.label || phase }
async function loadHistory(page: number) {
  historyLoading.value = true
  try {
    const data = await fetchPhaseHistory(props.task.id, page)
    history.value = data.items; historyTotal.value = data.total; historyPage.value = page
    historyOpen.value = true
  } catch (e) { ui.toast((e as Error).message, 'error') }
  finally { historyLoading.value = false }
}

function startEdit(node: TimelineNode) {
  if (!node.phase) return
  editingPhase.value = node.phase
  editingValue.value = node.value.replace(' ', 'T')
  editingReason.value = ''
}

function cancelEdit() {
  editingPhase.value = ''
  editingValue.value = ''
}

async function punchNow(node: TimelineNode) {
  if (!node.phase) return
  savingPhase.value = node.phase
  try {
    await punchTaskPhase(props.task.id, { phase: node.phase, expected_version: props.task.phase_version })
    ui.toast(`${node.label}已记录`, 'success')
    emit('changed')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    savingPhase.value = ''
  }
}

async function submitEdit(node: TimelineNode) {
  if (!node.phase) return
  if (!editingValue.value) {
    ui.toast('请选择时间', 'warning')
    return
  }
  if (!editingReason.value.trim()) { ui.toast('请填写补录或修订原因', 'warning'); return }
  savingPhase.value = node.phase
  try {
    await punchTaskPhase(props.task.id, {
      phase: node.phase,
      occurred_at: editingValue.value,
      expected_version: props.task.phase_version,
      reason: editingReason.value.trim(),
    })
    ui.toast(`${node.label}已更新`, 'success')
    cancelEdit()
    emit('changed')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    savingPhase.value = ''
  }
}
</script>

<style scoped>
.history-button { align-self: flex-start; min-height: 44px; }
.phase-history-row { padding: 12px 0; border-bottom: 1px solid var(--el-border-color); overflow-wrap: anywhere; line-height: 1.7; }
.task-timeline {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 4px;
  width: 100%;
}
.tl-node {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  flex-wrap: wrap;
}
.tl-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1px solid var(--itsm-text-muted);
  flex-shrink: 0;
}
.tl-done .tl-dot {
  background: var(--el-color-success);
  border-color: var(--el-color-success);
}
.tl-label {
  width: 64px;
  color: var(--itsm-text-muted);
  flex-shrink: 0;
}
.tl-time {
  min-width: 132px;
}
.tl-missing {
  color: var(--itsm-text-muted);
}
.tl-picker {
  width: 180px;
}
.tl-summary {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--itsm-text-muted);
  margin-top: 2px;
}
.tl-total,
.tl-effort {
  color: var(--el-color-primary);
}
.tl-hint {
  font-size: 12px;
  color: var(--el-color-warning);
}
@media (max-width: 767px) {
  .tl-btn {
    min-height: 44px;
  }
  .tl-label {
    width: 72px;
  }
}
</style>
