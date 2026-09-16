<template>
  <div class="task-timeline">
    <div v-for="node in nodes" :key="node.key" class="tl-node" :class="{ 'tl-done': !!node.value }">
      <span class="tl-dot" />
      <span class="tl-label">{{ node.label }}</span>
      <template v-if="node.phase && editingPhase === node.phase">
        <el-date-picker v-model="editingValue" type="datetime" size="small"
          value-format="YYYY-MM-DDTHH:mm" format="YYYY-MM-DD HH:mm"
          placeholder="选择时间" class="tl-picker" />
        <el-button size="small" type="primary" class="tl-btn"
          :loading="savingPhase === node.phase" @click="submitEdit(node)">确定</el-button>
        <el-button size="small" class="tl-btn" @click="cancelEdit">取消</el-button>
      </template>
      <template v-else>
        <span class="tl-time" :class="{ 'tl-missing': !node.value }">
          {{ node.value || '未记录' }}
        </span>
        <template v-if="node.phase && canPunch">
          <el-button size="small" class="tl-btn" :loading="savingPhase === node.phase"
            @click="punchNow(node)">现在</el-button>
          <el-button v-if="node.value" size="small" text class="tl-btn"
            @click="startEdit(node)">修改</el-button>
        </template>
      </template>
    </div>

    <div class="tl-summary">
      <span>去程 {{ segments.travel_out_text || '-' }}</span>
      <span>等待 {{ segments.wait_text || '-' }}</span>
      <span>现场 {{ segments.work_text || '-' }}</span>
      <span>返程 {{ segments.travel_back_text || '-' }}</span>
      <span class="tl-total">总跨度 {{ segments.total_text || '-' }}</span>
      <span class="tl-effort">{{ task.actual_effort ?? 0 }} 人天</span>
    </div>
    <div v-if="pendingPhases" class="tl-hint">待补阶段：{{ pendingPhases }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useUiStore } from '@/stores/ui'
import { useUserStore } from '@/stores/user'
import {
  punchTaskPhase,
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

const canPunch = computed(() => user.hasPerm('task:schedule'))
const segments = computed<TaskTimingSegments>(() => props.task.segments || EMPTY_SEGMENTS)
const pendingPhases = computed(() => (props.task.missing_phases || []).join('、'))
const nodes = computed<TimelineNode[]>(() => [
  { key: 'depart', phase: 'depart', label: '出发', value: props.task.departed_at },
  { key: 'arrive', phase: 'arrive', label: '到达现场', value: props.task.arrived_at },
  { key: 'start', phase: null, label: '开始实施', value: props.task.actual_start },
  { key: 'field_end', phase: 'field_end', label: '现场结束', value: props.task.field_ended_at },
  { key: 'return', phase: 'return', label: '返程结束', value: props.task.returned_at },
])

const editingPhase = ref<TaskPhaseCode | ''>('')
const editingValue = ref('')
const savingPhase = ref<TaskPhaseCode | ''>('')

function startEdit(node: TimelineNode) {
  if (!node.phase) return
  editingPhase.value = node.phase
  editingValue.value = node.value.replace(' ', 'T')
}

function cancelEdit() {
  editingPhase.value = ''
  editingValue.value = ''
}

async function punchNow(node: TimelineNode) {
  if (!node.phase) return
  savingPhase.value = node.phase
  try {
    await punchTaskPhase(props.task.id, { phase: node.phase })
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
  savingPhase.value = node.phase
  try {
    await punchTaskPhase(props.task.id, {
      phase: node.phase,
      occurred_at: editingValue.value,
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
