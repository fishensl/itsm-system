<template>
  <section class="execution-clock" aria-label="本人实施记录">
    <strong>本人第 {{ execution.visit_no }} 次实施</strong>
    <p v-if="execution.unavailable_reason">{{ execution.unavailable_reason }}</p>
    <p v-if="execution.quality === 'pending_daily_confirmation'">跨日记录待核定，暂不计入确认人天。</p>
    <p v-else-if="execution.person_days != null">本次实施：{{ execution.person_days }} 人天</p>
    <details><summary>本人阶段时间</summary><dl>
      <template v-for="phase in execution.phases" :key="phase.code"><dt>{{ phase.label }}</dt><dd>{{ phase.applicable ? phase.time || '未记录' : '不适用' }}</dd></template>
    </dl></details>
    <div v-if="(!execution.id && execution.next_action) || returning" class="execution-options">
      <el-select v-model="mode" aria-label="本次工作方式" :disabled="busy">
        <el-option label="现场出差" value="onsite" /><el-option label="远程处置" value="remote" /><el-option label="驻场实施" value="resident" />
      </el-select>
      <el-input v-if="returning" v-model="reason" placeholder="填写本次返场实施原因" aria-label="返场原因" maxlength="500" :disabled="busy" />
    </div>
    <div class="clock-actions">
      <el-button v-if="next" type="primary" :loading="busy" @click="punch">{{ labels[next] || next }}</el-button>
      <el-button v-if="execution.can_new_visit && !returning" :disabled="busy" @click="returning = true">新增返场实施</el-button>
      <el-button v-if="returning" :disabled="busy" @click="returning = false">取消返场</el-button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <details v-if="execution.id" @toggle="loadHistory">
      <summary>最近 30 次本人实施</summary>
      <p v-if="historyError" role="alert">{{ historyError }}</p>
      <div v-for="visit in history" :key="visit.id" class="visit-history">
        <strong>第 {{ visit.visit_no }} 次 {{ visit.reason }}</strong>
        <dl><template v-for="phase in visit.phases.filter(p => p.applicable)" :key="phase.code"><dt>{{ phase.label }}</dt><dd>{{ phase.time || '未记录' }}</dd></template></dl>
      </div>
    </details>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import request from '@/utils/request'
export interface PersonalExecution {
  unavailable_reason?: string
  id: number; version: number; visit_no: number; work_mode: string; next_action: string | null
  reason?: string
  can_new_visit: boolean; quality: string; person_days: number | null
  phases: { code: string; label: string; time: string; applicable: boolean }[]
}
const props = defineProps<{ execution: PersonalExecution; kind: 'task' | 'ticket'; entityId: number }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const busy = ref(false), error = ref(''), returning = ref(false), reason = ref(''), mode = ref(props.execution.work_mode)
const history = ref<PersonalExecution[]>([]), historyError = ref('')
async function loadHistory(event: Event) {
  if (!(event.target as HTMLDetailsElement).open) return
  try { history.value = await request<PersonalExecution[]>({ url: `/api/${props.kind === 'task' ? 'task-schedule' : 'tickets'}/${props.entityId}/execution` }); historyError.value = '' }
  catch (e) { historyError.value = (e as Error).message }
}
const labels = computed<Record<string, string>>(() => Object.fromEntries(props.execution.phases.map(p => [p.code, p.label])))
const next = computed(() => returning.value || (!props.execution.id && props.execution.next_action) ? (mode.value === 'onsite' ? 'depart' : 'start') : props.execution.next_action)
let retryKey = '', retrySignature = ''
watch(() => props.execution.id, () => { mode.value = props.execution.work_mode; returning.value = false })
async function punch() {
  if (!next.value || busy.value) return
  if (returning.value && !reason.value.trim()) { error.value = '请填写返场实施原因'; return }
  const payload = { phase: next.value, segment_id: props.execution.id, expected_version: props.execution.version,
    work_mode: mode.value, new_visit: returning.value, reason: reason.value.trim() }
  const signature = JSON.stringify(payload)
  if (signature !== retrySignature) { retrySignature = signature; retryKey = `${Date.now()}-${crypto.getRandomValues(new Uint32Array(2)).join('-')}` }
  busy.value = true; error.value = ''
  try {
    await request({ url: `/api/${props.kind === 'task' ? 'task-schedule' : 'tickets'}/${props.entityId}/execution`, method: 'POST', data: { ...payload, request_key: retryKey } })
    returning.value = false; emit('changed')
  } catch (e) { error.value = (e as Error).message; emit('changed') }
  finally { busy.value = false }
}
</script>
<style scoped>
.execution-clock { display: grid; gap: 8px; margin-block: 12px; } p { margin: 0; }
.execution-options { display: grid; gap: 8px; } .clock-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.clock-actions :deep(.el-button) { min-height: 44px; margin-left: 0; }
dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 12px; } dd { margin: 0; overflow-wrap: anywhere; }
summary { min-height: 44px; display: flex; align-items: center; cursor: pointer; }
</style>
