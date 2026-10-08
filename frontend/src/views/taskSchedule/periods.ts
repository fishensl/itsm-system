export const quarterOptions = [
  { value: 'quarter_1', label: '一季度' },
  { value: 'quarter_2', label: '二季度' },
  { value: 'quarter_3', label: '三季度' },
  { value: 'quarter_4', label: '四季度' },
] as const

export function currentQuarterPeriod(now = new Date()): string {
  const month = Number(new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Shanghai', month: 'numeric',
  }).format(now))
  return `quarter_${Math.ceil(month / 3)}`
}
