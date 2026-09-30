<template>
  <section class="execution-clock" aria-label="本人实施记录">
    <strong>{{ execution.source === 'legacy' || execution.source === 'attention' ? '历史任务阶段' : `本人第 ${execution.visit_no} 次实施` }} · {{ execution.stage_label }}</strong>
    <p v-if="execution.unavailable_reason">{{ execution.unavailable_reason }}</p>
    <p v-if="execution.quality === 'pending_daily_confirmation'">跨日记录待核定，暂不计入确认人天。</p>
    <p v-else-if="execution.person_days != null">本次实施：{{ execution.person_days }} 人天</p>
    <p v-if="lastPhase">{{ lastPhase.label }}：{{ lastPhase.time }}</p>
    <details><summary>阶段时间</summary><dl>
      <template v-for="phase in execution.phases" :key="phase.code"><dt>{{ phase.label }}</dt><dd>{{ phase.applicable ? phase.time || '未记录' : '不适用' }}</dd></template>
    </dl></details>
    <div v-if="firstPersonal || returning" class="execution-options">
      <el-select v-model="mode" aria-label="本次工作方式" :disabled="busy">
        <el-option label="现场出差" value="onsite" /><el-option label="远程处置" value="remote" /><el-option label="驻场实施" value="resident" />
      </el-select>
      <el-input v-if="returning" v-model="reason" placeholder="填写本次返场实施原因" aria-label="返场原因" maxlength="500" :disabled="busy" />
    </div>
    <el-input v-if="execution.requires_reason" v-model="reason" placeholder="填写取消任务的实际收尾原因" maxlength="500" />
    <div class="clock-actions">
      <el-button v-if="next" type="primary" :loading="busy" @click="punch">{{ actionLabel }}</el-button>
      <el-button v-if="execution.can_new_visit && !returning" :disabled="busy" @click="returning = true">新增返场实施</el-button>
      <el-button v-if="returning" :disabled="busy" @click="returning = false">取消返场</el-button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <details v-if="execution.id || execution.can_manage" @toggle="loadHistory">
      <summary>{{ execution.can_manage ? '人员实施与更正记录' : '最近 30 次本人实施' }}</summary>
      <p v-if="historyError" role="alert">{{ historyError }}</p>
      <div v-for="visit in history" :key="visit.id" class="visit-history">
        <strong>{{ visit.user_name }} · 第 {{ visit.visit_no }} 次 {{ visit.reason }}</strong>
        <dl><template v-for="phase in visit.phases.filter(p => p.applicable)" :key="phase.code"><dt>{{ phase.label }}</dt><dd>{{ phase.time || '未记录' }}</dd></template></dl>
        <el-button v-if="visit.can_correct" @click="beginCorrection(visit)">按事实补录 / 更正</el-button>
        <p v-for="(event, i) in visit.events?.filter(e => e.source !== 'clock')" :key="i">{{ labels[event.phase] }}：{{ event.previous_at || '未记录' }} → {{ event.occurred_at }}；原因：{{ event.reason }}（记录于 {{ event.recorded_at }}）</p>
      </div>
    </details>
    <el-dialog v-model="correctionOpen" title="按事实更正阶段" width="min(520px, 94vw)" append-to-body>
      <p>填写实际发生的北京时间及依据；已提交的实施起止保持冻结。</p>
      <el-select v-model="correctionPhase" aria-label="更正阶段"><el-option v-for="p in correctionVisit?.phases.filter(p => p.applicable)" :key="p.code" :value="p.code" :label="p.label" /></el-select>
      <el-date-picker v-model="correctionTime" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" placeholder="实际时间（北京时间）" />
      <el-input v-model="correctionReason" placeholder="更正原因与依据" maxlength="500" />
      <p v-if="correctionError" role="alert">{{ correctionError }}</p>
      <template #footer><el-button :loading="busy" type="primary" @click="saveCorrection">保存更正</el-button></template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import request from '@/utils/request'
export interface PersonalExecution {
  source?: 'personal' | 'legacy' | 'attention'; action_label?: string; stage_label?: string
  can_upload?: boolean; can_submit?: boolean; can_manage?: boolean; requires_reason?: boolean
  user_name?: string; can_correct?: boolean
  events?: {phase: string; source: string; reason: string; occurred_at: string; previous_at: string; recorded_at: string}[]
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
const lastPhase = computed(() => [...props.execution.phases].reverse().find(p => p.applicable && p.time))
const firstPersonal = computed(() => (!props.execution.source || props.execution.source === 'personal') && !props.execution.id && !!props.execution.next_action)
const next = computed(() => returning.value || firstPersonal.value ? (mode.value === 'onsite' ? 'depart' : 'start') : props.execution.next_action)
const actionLabel = computed(() => firstPersonal.value || returning.value ? (next.value === 'depart' ? '出发打卡' : '开始实施') : props.execution.action_label || labels.value[next.value || ''])
let retryKey = '', retrySignature = ''
watch(() => [props.execution.id, props.execution.source, props.execution.work_mode], () => { mode.value = props.execution.work_mode; returning.value = false })
async function punch() {
  if (!next.value || busy.value) return
  if ((returning.value || props.execution.requires_reason) && !reason.value.trim()) { error.value = '请填写返场实施或异常收尾原因'; return }
  const payload = { phase: next.value, segment_id: props.execution.id, expected_version: props.execution.version,
    source: props.execution.source, work_mode: mode.value, new_visit: returning.value, reason: reason.value.trim() }
  const signature = JSON.stringify(payload)
  if (signature !== retrySignature) { retrySignature = signature; retryKey = `${Date.now()}-${crypto.getRandomValues(new Uint32Array(2)).join('-')}` }
  busy.value = true; error.value = ''
  try {
    await request({ url: `/api/${props.kind === 'task' ? 'task-schedule' : 'tickets'}/${props.entityId}/execution`, method: 'POST', data: { ...payload, request_key: retryKey } })
    returning.value = false; emit('changed')
  } catch (e) { error.value = (e as Error).message; emit('changed') }
  finally { busy.value = false }
}
const correctionOpen = ref(false), correctionVisit = ref<PersonalExecution>(), correctionPhase = ref(''), correctionTime = ref(''), correctionReason = ref(''), correctionError = ref('')
function beginCorrection(visit: PersonalExecution) {
  correctionVisit.value = visit; correctionPhase.value = ''; correctionTime.value = ''; correctionReason.value = ''; correctionError.value = ''; correctionOpen.value = true
}
async function saveCorrection() {
  if (!correctionVisit.value || busy.value) return
  if (!correctionPhase.value || !correctionTime.value || !correctionReason.value.trim()) { correctionError.value = '阶段、实际时间和原因均必填'; return }
  busy.value = true
  try {
    await request({ url: `/api/${props.kind === 'task' ? 'task-schedule' : 'tickets'}/${props.entityId}/execution/correction`, method: 'POST', data: {
      segment_id: correctionVisit.value.id, expected_version: correctionVisit.value.version, phase: correctionPhase.value, value: correctionTime.value, reason: correctionReason.value.trim(),
    } }); correctionOpen.value = false; history.value = []; emit('changed')
  } catch (e) { correctionError.value = (e as Error).message }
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
