import request from '@/utils/request'
import type { PersonalExecution } from '@/components/ExecutionClock.vue'

export interface TaskPhaseEvent {
  id: number; phase: string; phase_version: number; occurred_at: string | null
  previous_at: string | null; recorded_at: string; actor_name: string
  source: string; reason: string; supersedes_id: number | null
}
export function fetchPhaseHistory(id: number, page = 1) {
  return request<{ items: TaskPhaseEvent[]; total: number; page: number }>({
    url: `/api/task-schedule/${id}/phase-history`, params: { page }, method: 'GET',
  })
}
import type { WorkCalendarData } from '@/utils/workCalendar'

export type TaskPhaseCode = 'depart' | 'arrive' | 'start' | 'field_end' | 'return'

export interface TaskTimingSegments {
  travel_out_seconds: number | null
  travel_out_text: string
  wait_seconds: number | null
  wait_text: string
  work_seconds: number | null
  work_text: string
  travel_back_seconds: number | null
  travel_back_text: string
  total_seconds: number | null
  total_text: string
}

export interface TaskTimingPayload {
  departed_at: string
  arrived_at: string
  field_ended_at: string
  returned_at: string
  segments: TaskTimingSegments
  missing_phases: string[]
  actual_effort: number | null
}

export interface TaskScheduleItem {
  execution?: PersonalExecution
  implementation_ended_at?: string
  first_submitted_at?: string
  participant_user_ids?: number[]
  work_mode?: 'onsite' | 'remote' | 'resident'
  work_mode_reason?: string
  phase_version?: number
  not_applicable_phases?: TaskPhaseCode[]
  next_action?: TaskPhaseCode | null
  id: number
  title: string
  status: string
  priority: string
  task_type: string
  customer_id: number
  customer_name: string
  assignee_id: number | null
  assignee_name: string
  planned_start: string
  planned_end: string
  scheduled_start: string
  scheduled_end: string
  visit_at: string
  estimated_effort: number | null
  actual_effort: number | null
  actual_start: string
  actual_end: string
  actual_duration_hours: number | null
  actual_duration_text: string
  departed_at: string
  arrived_at: string
  field_ended_at: string
  returned_at: string
  segments: TaskTimingSegments
  missing_phases: string[]
  overdue: boolean
  source: string
  remark: string
  contract_exception_status: string
  contract_exception_reason: string
  contract_exception_by: string
  contract_exception_at: string
}

export interface TaskScheduleData {
  tasks: TaskScheduleItem[]
  status_groups?: Record<string, TaskScheduleItem[]>
  engineer_groups?: Record<string, TaskScheduleItem[]>
  engineers: Array<{ id: number; name: string }>
  customers: Array<{ id: number; name: string }>
  kpi: {
    total: number
    pending: number
    scheduled: number
    running: number
    reviewing: number
    returned: number
    done: number
    contract_review: number
    overdue: number
    est_effort: number
    act_effort: number
  }
  view: string
}

export interface TaskScheduleQuery {
  task_id?: number
  view?: string
  period?: string
  start_from?: string
  start_to?: string
  scheduled_from?: string
  scheduled_to?: string
  statuses?: string
  q?: string
  status?: string
  overdue?: string
  customer_id?: number
  engineer_id?: number
}

export function fetchTaskSchedule(params: TaskScheduleQuery) {
  return request<TaskScheduleData>({ url: '/api/task-schedule', method: 'GET', params })
}

export function createTaskSchedule(data: Record<string, unknown>) {
  return request<{ id: number }>({ url: '/api/task-schedule', method: 'POST', data })
}

export function updateTaskSchedule(id: number, data: Record<string, unknown>) {
  return request<null>({ url: `/api/task-schedule/${id}`, method: 'PUT', data })
}

export function deleteTaskSchedule(id: number) {
  return request<null>({ url: `/api/task-schedule/${id}`, method: 'DELETE' })
}

export function fetchTaskWorkCalendar() {
  return request<WorkCalendarData>({
    url: '/api/task-schedule/work-calendar',
    method: 'GET',
  })
}

export function punchTaskPhase(
  id: number,
  payload: { phase: TaskPhaseCode; occurred_at?: string; clear?: boolean; expected_version?: number; reason?: string },
) {
  return request<TaskTimingPayload>({
    url: `/api/task-schedule/${id}/phase`,
    method: 'POST',
    data: payload,
  })
}

export function reviewTaskContract(id: number, approved: boolean, comment = '') {
  return request<{ id: number; status: string; contract_exception_status: string }>({
    url: `/api/task-schedule/${id}/contract-review`,
    method: 'POST',
    data: { approved, comment },
  })
}

export function batchTaskSchedule(ids: number[], action: 'status' | 'assign' | 'delete', value?: unknown) {
  return request<{ count: number }>({
    url: '/api/task-schedule/batch',
    method: 'POST',
    data: { ids, action, value },
  })
}

export function fetchImportTemplate() {
  return request<{ filename: string; content: string }>({ url: '/api/task-schedule/import-template', method: 'GET' })
}

export function exportTaskSchedule(params: TaskScheduleQuery) {
  return request<{ filename: string; content: string; count: number }>({
    url: '/api/task-schedule/export',
    method: 'GET',
    params,
  })
}

export function importTaskSchedule(formData: FormData) {
  return request<{ message: string }>({
    url: '/api/task-schedule/import',
    method: 'POST',
    data: formData,
  })
}

export interface RequiredAssets {
  report: boolean
  config_zip: boolean
  config_text: boolean
  topology: boolean
  asset_list: boolean
}

export interface RequiredAssetsData {
  required_assets: RequiredAssets
  devices: Array<{
    id: number
    device_name: string
    device_type: string
    ip_address: string
    is_in_use: boolean
  }>
  reviewers: Array<{
    id: number
    name: string
    department_name: string
    responsible_departments: string[]
    is_department_head: boolean
  }>
  default_reviewer_id: number | null
  upload_limits: {
    request_mb: number
    config_zip_mb: number
  }
}

export function fetchRequiredAssets(id: number) {
  return request<RequiredAssetsData>({ url: `/api/task-schedule/${id}/required-assets`, method: 'GET' })
}

/** 下载后端返回的 base64 文件（UTF-8 文件名安全解码） */
export function downloadBase64(b64: string, filename: string) {
  const bin = atob(b64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  const blob = new Blob([bytes], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = decodeURIComponent(filename)
  a.click()
  URL.revokeObjectURL(url)
}
