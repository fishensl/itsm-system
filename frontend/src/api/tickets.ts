import request from '@/utils/request'
import { buildQueryUrl } from '@/utils/queryUrl'
import type { PageResult } from '@/types'
import type { SubmissionVersion } from './inspections'

export { versionReportUrl } from './inspections'

export interface TicketTiming {
  source: 'events' | 'snapshot' | 'estimated' | 'unknown' | 'ticket' | 'manual'
  cycle_no: number
  reported_at: string
  started_at: string
  finished_at: string
  response_seconds: number
  response_duration_text: string
  handling_seconds: number
  handling_duration_text: string
  handling_person_days: number | null
  closure_seconds: number | null
  closure_duration_text: string
  suspended_business_seconds: number
  is_estimated: boolean
  estimate_reason: string
  finish_source: string
  effort_rule?: string
  timing_quality?: 'historical' | 'unknown' | 'estimated' | 'complete'
  algorithm_version: number
  calendar_version: string
  active: boolean
  source_ticket_id?: number | null
}

export interface Ticket {
  id: number
  number: string
  title: string
  status: string
  priority: string
  customer_id: number | null
  customer_name: string
  reporter: string
  reporter_phone: string
  fault_location: string
  visit_at: string
  /** 外网工单客户最小集（名称/办公室/门牌号/地图定位）；内网为 null */
  customer: { name: string; office: string; office_room: string; map_location: string } | null
  related_device_id: number | null
  related_device_name: string
  assigned_to: string
  created_by: string
  created_at: string
  fault_category_id: number | null
  /** 三级分级分类（与故障管理页一致） */
  fault_category_level1?: string
  fault_category_level2?: string
  fault_category_level3?: string
  fault_category?: string
  severity_level: string
  source_type: string
  diagnosis: string
  solution: string
  description: string
  audit_status: string
  audit_by: string
  audit_at: string
  audit_comment: string
  accept_status: string
  accept_comment: string
  report_file: boolean
  report_name: string
  complete: boolean
  missing_fields: string[]
  assigned_at: string
  accepted_at: string
  completed_at: string
  reported_at: string
  handling_started_at: string
  handling_finished_at: string
  response_duration: string
  handling_duration: string
  handling_person_days: number | null
  closure_duration: string
  timing_source: string
  timing: TicketTiming
  // V28: 挂起 / 处置进展 / 合同例外
  suspended: boolean
  suspended_at: string
  suspended_seconds: number
  contract_exception_status: string
  contract_exception_reason: string
  progresses: TicketProgress[]
  suspends: TicketSuspend[]
  logs?: TicketLog[]
}

export interface TicketProgress {
  content: string
  photos: string[]
  operator: string
  created_at: string
}

export interface TicketSuspend {
  reason: string
  operator: string
  started_at: string
  ended_at: string
  duration: string
}

export interface TicketLog {
  action: string
  operator: string
  comment: string
  created_at: string
}

export interface TicketQuery {
  page?: number
  page_size?: number
  search?: string
  status?: string
  priority?: string
  customer_id?: number
  scope?: string
  date_from?: string
  date_to?: string
  incomplete_only?: number
}

export interface TicketActionPayload {
  action: string
  assignee?: string
  visit_at?: string
  remark?: string
  approved?: boolean
  diagnosis?: string
  solution?: string
  requirements?: string
  note?: string
}

export { TICKET_STATUS_TAG } from '@/utils/status'

export function fetchTickets(params: TicketQuery) {
  return request<PageResult<Ticket>>({ url: '/api/tickets', method: 'GET', params })
}

export function fetchTicket(id: number) {
  return request<Ticket>({ url: `/api/tickets/${id}`, method: 'GET' })
}

export function createTicket(data: Record<string, unknown>) {
  return request<{ id: number; number: string }>({ url: '/api/tickets', method: 'POST', data })
}

export function updateTicket(id: number, data: Record<string, unknown>) {
  return request<null>({ url: `/api/tickets/${id}`, method: 'PUT', data })
}

export function deleteTicket(id: number) {
  return request<null>({ url: `/api/tickets/${id}`, method: 'DELETE' })
}

export function archiveTicketAsCase(id: number) {
  return request<{ id: number }>({ url: `/api/tickets/${id}/archive-as-case`, method: 'POST' })
}

export function ticketAction(id: number, payload: TicketActionPayload) {
  return request<null>({ url: `/api/tickets/${id}/action`, method: 'POST', data: payload })
}

/** 提交处理结果（report_file 可选；multipart：action + report_file + diagnosis + solution + remark） */
export function ticketActionSubmit(id: number, formData: FormData) {
  return request<null>({ url: `/api/tickets/${id}/action`, method: 'POST', data: formData })
}

/** 添加处置进展（multipart：content + photos 多图） */
export function ticketAddProgress(id: number, formData: FormData) {
  return request<null>({ url: `/api/tickets/${id}/action`, method: 'POST', data: formData })
}

export function fetchTicketVersions(id: number) {
  return request<SubmissionVersion[]>({ url: `/api/tickets/${id}/versions`, method: 'GET' })
}

export interface TicketDicts {
  customers: { id: number; name: string; region_id: number | null;
    contract_status?: string; contract_end_date?: string }[]
  /** 三级分类树（与故障管理页一致） */
  fault_types: import('./faults').FaultCategoryNode[]
  statuses: string[]
  priorities: string[]
  /** 严重级别：P1-紧急/P2-高/P3-中/P4-低 */
  severity_levels?: string[]
  devices: { id: number; device_name: string; customer_id: number | null }[]
}

export function fetchTicketDicts() {
  return request<TicketDicts>({ url: '/api/dicts/tickets', method: 'GET' })
}

/** 工单记录兼容下载 URL（带筛选参数） */
export function ticketExportUrl(params: Record<string, unknown>) {
  return buildQueryUrl('/tickets/export', params)
}

export function ticketReportsZipUrl(params: Record<string, unknown>) {
  return buildQueryUrl('/tickets/reports-zip', params)
}

/** 工单导出（V24：列选择 + 客户 + 创建时间范围） */
export function exportTickets(params: Record<string, unknown>) {
  return request<{ filename: string; content: string }>({
    url: '/api/tickets/export',
    method: 'POST',
    data: params,
  })
}

/** 工单处理报告包（V24：最新版本 → zip，一次性下载链接） */
export function exportTicketBundle(params: Record<string, unknown>) {
  return request<{ filename: string; download_url: string }>({
    url: '/api/tickets/export-bundle',
    method: 'POST',
    data: params,
  })
}
