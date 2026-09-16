import request from '@/utils/request'

export type ReportTab = 'all' | 'inspection' | 'fault' | 'ticket' | 'file'

export type ReportRowType = 'inspection' | 'fault' | 'ticket' | 'file'

/** 报告中心统一行：巡检/故障/工单/报告文件四类记录（列表式） */
export interface ReportRow {
  id: number | string
  type: ReportRowType
  customer_id: number | null
  customer_name: string
  title: string
  /** 巡检日期 / 故障时间 / 工单创建时间 / 文件修改时间 */
  date: string
  /** 巡检审核状态 / 故障结果 / 工单状态 / 文件报告类型 */
  status: string
  report_name: string
  report_url: string
  has_report: boolean
  size_display: string
  report_files?: Array<{
    name: string
    url: string
    size_display: string
    deletable: boolean
    /** 上传目录文件：可经 /api/reports/upload-file 删除 */
    upload_deletable?: boolean
  }>
}

export interface ReportStats {
  customers: number
  total: number
}

export interface ReportsData {
  items: ReportRow[]
  total: number
  stats: ReportStats
}

export interface ReportsQuery {
  tab?: ReportTab
  date_from?: string
  date_to?: string
  customer_id?: number
  search?: string
  page?: number
  page_size?: number
}

export function fetchReports(params: ReportsQuery) {
  return request<ReportsData>({ url: '/api/reports', method: 'GET', params })
}

/** 类型中文映射（DataTable valueMap 用） */
export const REPORT_TYPE_MAP: Record<string, string> = {
  inspection: '巡检',
  fault: '故障',
  ticket: '工单',
  file: '报告文件',
}

export const REPORT_TYPE_TAG: Record<string, 'primary' | 'success' | 'warning' | 'danger' | 'info'> = {
  inspection: 'primary',
  fault: 'danger',
  ticket: 'warning',
  file: 'success',
}

// ==================== 工时分析 ====================

export interface WorktimeTask {
  id: number
  title: string
  customer_id: number
  customer_name: string
  engineer_id: number | null
  engineer_name: string
  status: string
  start_at: string
  end_at: string
  departed_at: string
  arrived_at: string
  actual_start: string
  field_ended_at: string
  returned_at: string
  travel_out_seconds: number | null
  wait_seconds: number | null
  work_seconds: number | null
  travel_back_seconds: number | null
  total_seconds: number | null
  total_text: string
  person_days: number
  is_running: boolean
  missing_phases: string[]
  historical_estimate: boolean
}

export interface WorktimeBucket {
  task_count: number
  person_days: number
  travel_out_seconds: number
  wait_seconds: number
  work_seconds: number
  travel_back_seconds: number
  total_seconds: number
  total_text: string
}

export interface WorktimeCustomerBucket extends WorktimeBucket {
  customer_id: number
  customer_name: string
}

export interface WorktimeMonthBucket extends WorktimeBucket {
  month: string
}

export interface WorktimeData {
  range: { date_from: string; date_to: string }
  totals: WorktimeBucket & {
    missing_phase_count: number
    running_count: number
  }
  by_customer: WorktimeCustomerBucket[]
  by_month: WorktimeMonthBucket[]
  tasks: WorktimeTask[]
  options: {
    customers: Array<{ id: number; name: string }>
    engineers: Array<{ id: number; name: string }>
  }
  truncated: boolean
}

export interface WorktimeQuery {
  period?: string
  date_from?: string
  date_to?: string
  customer_id?: number | null
  engineer_id?: number | null
  status?: string
  include_running?: string
}

export function fetchWorktime(params: WorktimeQuery) {
  return request<WorktimeData>({ url: '/api/reports/worktime', method: 'GET', params })
}

export function exportWorktime(data: WorktimeQuery) {
  return request<{ filename: string; content: string; count: number; truncated: boolean }>({
    url: '/api/reports/worktime/export',
    method: 'POST',
    data,
  })
}
