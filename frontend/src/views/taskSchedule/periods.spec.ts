import { describe, expect, it } from 'vitest'
import { currentTaskPeriod, selectTaskPeriod, taskBoardParams, taskPeriodParams } from './periods'
import { TASK_STATUS, taskStatusLabel } from '@/utils/status'

describe('task schedule period defaults', () => {
  it.each([
    ['2026-03-31T15:59:59Z', 2026, 3, 1],
    ['2026-03-31T16:00:00Z', 2026, 4, 2],
    ['2026-06-30T16:00:00Z', 2026, 7, 3],
    ['2026-09-30T15:59:59Z', 2026, 9, 3],
    ['2026-09-30T16:00:00Z', 2026, 10, 4],
    ['2026-12-31T16:00:00Z', 2027, 1, 1],
  ])('uses Beijing business date at %s', (instant, year, month, quarter) => {
    expect(currentTaskPeriod(new Date(instant))).toEqual({ year, month, quarter, mode: 'quarter' })
  })
  it('shows pending arrangement without changing stored statuses', () => {
    expect(TASK_STATUS.PENDING).toBe('待执行')
    expect(taskStatusLabel(TASK_STATUS.PENDING)).toBe('待安排')
    expect(taskStatusLabel(TASK_STATUS.SCHEDULED)).toBe('已安排')
  })
})

describe('compact year, month and quarter selection', () => {
  const october = currentTaskPeriod(new Date('2026-10-08T00:00:00Z'))
  it('defaults to Q4 and preserves Q4 while selecting another year', () => {
    expect(taskPeriodParams(october)).toEqual({ period: '', start_from: '2026-10-01', start_to: '2026-12-31' })
    expect(taskPeriodParams(selectTaskPeriod(october, 'year', 2025))).toEqual({ period: '', start_from: '2025-10-01', start_to: '2025-12-31' })
  })
  it('switches month mode and synchronizes the quarter, including leap February', () => {
    const month = selectTaskPeriod(selectTaskPeriod(october, 'year', 2024), 'month', 2)
    expect(month).toEqual({ year: 2024, month: 2, quarter: 1, mode: 'month' })
    expect(taskPeriodParams(month)).toEqual({ period: '', start_from: '2024-02-01', start_to: '2024-02-29' })
    expect(taskPeriodParams(selectTaskPeriod(month, 'year', 2025)).start_to).toBe('2025-02-28')
  })
  it('keeps a month inside its quarter and resets to quarter start otherwise', () => {
    const november = selectTaskPeriod(october, 'month', 11)
    expect(selectTaskPeriod(november, 'quarter', 4).month).toBe(11)
    expect(selectTaskPeriod(november, 'quarter', 2)).toEqual({ year: 2026, month: 4, quarter: 2, mode: 'quarter' })
  })
  it('full year and all time have unambiguous bounds', () => {
    expect(taskPeriodParams({ ...october, mode: 'year' })).toEqual({ period: '', start_from: '2026-01-01', start_to: '2026-12-31' })
    expect(taskPeriodParams({ ...october, mode: 'all' })).toEqual({ period: '' })
    expect(selectTaskPeriod({ ...october, mode: 'all' }, 'year', 2025).mode).toBe('year')
  })
  it('preserves search/customer/status/view and removes time bounds for a supplement link', () => {
    const query = { q: '巡检', customer_id: 7, status: '待执行', view: 'engineer' }
    expect(taskBoardParams(query, october)).toEqual({ ...query, ...taskPeriodParams(october) })
    expect(taskBoardParams(query, october, 9)).toEqual({ ...query, period: '', task_id: 9 })
    expect(taskBoardParams(query, { ...october, mode: 'all' })).toEqual({ ...query, period: '' })
    expect(taskBoardParams({ ...query, start_from: '2020-01-01', start_to: '2020-01-31' }, { ...october, mode: 'all' }))
      .toEqual({ ...query, period: '' })
  })
})
