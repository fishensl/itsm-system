import { describe, expect, it } from 'vitest'
import { currentQuarterPeriod } from './periods'
import { TASK_STATUS, taskStatusLabel } from '@/utils/status'

describe('task schedule period defaults', () => {
  it.each([
    ['2026-03-31T15:59:59Z', 'quarter_1'],
    ['2026-03-31T16:00:00Z', 'quarter_2'],
    ['2026-06-30T16:00:00Z', 'quarter_3'],
    ['2026-09-30T15:59:59Z', 'quarter_3'],
    ['2026-09-30T16:00:00Z', 'quarter_4'],
    ['2026-12-31T16:00:00Z', 'quarter_1'],
  ])('uses Beijing business date at %s', (instant, expected) => {
    expect(currentQuarterPeriod(new Date(instant))).toBe(expected)
  })
  it('shows pending arrangement without changing stored statuses', () => {
    expect(TASK_STATUS.PENDING).toBe('待执行')
    expect(taskStatusLabel(TASK_STATUS.PENDING)).toBe('待安排')
    expect(taskStatusLabel(TASK_STATUS.SCHEDULED)).toBe('已安排')
  })
})
