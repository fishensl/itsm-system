export const quarterOptions = [
  { value: 1, label: '一季度' },
  { value: 2, label: '二季度' },
  { value: 3, label: '三季度' },
  { value: 4, label: '四季度' },
] as const

export type PeriodMode = 'year' | 'month' | 'quarter' | 'all'
export interface TaskPeriod {
  year: number
  month: number
  quarter: number
  mode: PeriodMode
}

export function currentTaskPeriod(now = new Date()): TaskPeriod {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: 'numeric',
  }).formatToParts(now)
  const year = Number(parts.find(part => part.type === 'year')?.value)
  const month = Number(parts.find(part => part.type === 'month')?.value)
  return { year, month, quarter: Math.ceil(month / 3), mode: 'quarter' }
}

export function selectTaskPeriod(current: TaskPeriod, unit: 'year' | 'month' | 'quarter', value: number): TaskPeriod {
  const limits = { year: [1000, 9999], month: [1, 12], quarter: [1, 4] }
  if (!Number.isInteger(value) || value < limits[unit][0]! || value > limits[unit][1]!) return current
  if (unit === 'year') {
    return { ...current, year: value, mode: current.mode === 'all' ? 'year' : current.mode }
  }
  if (unit === 'month') return { ...current, month: value, quarter: Math.ceil(value / 3), mode: 'month' }
  return {
    ...current, quarter: value, mode: 'quarter',
    month: Math.ceil(current.month / 3) === value ? current.month : (value - 1) * 3 + 1,
  }
}

/** Reuse the API's period bounds (scheduled dates, falling back to contract dates). */
export function taskPeriodParams(selection: TaskPeriod): { period: string; start_from?: string; start_to?: string } {
  if (selection.mode === 'all') return { period: '' }
  const startMonth = selection.mode === 'year' ? 1 : selection.mode === 'month' ? selection.month : (selection.quarter - 1) * 3 + 1
  const endMonth = selection.mode === 'year' ? 12 : selection.mode === 'month' ? selection.month : startMonth + 2
  const lastDay = new Date(Date.UTC(selection.year, endMonth, 0)).getUTCDate()
  const pad = (value: number) => String(value).padStart(2, '0')
  return {
    period: '',
    start_from: `${selection.year}-${pad(startMonth)}-01`,
    start_to: `${selection.year}-${pad(endMonth)}-${pad(lastDay)}`,
  }
}

export function taskBoardParams(query: Record<string, unknown>, selection: TaskPeriod, taskId?: number): Record<string, unknown> {
  const params = { ...query }
  delete params.start_from
  delete params.start_to
  Object.assign(params, taskPeriodParams(selection))
  if (taskId && Number.isInteger(taskId) && taskId > 0) {
    delete params.start_from
    delete params.start_to
    return { ...params, task_id: taskId }
  }
  return params
}
