import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

describe('worktime analytics page', () => {
  const source = readFileSync(resolve(process.cwd(), 'src/views/worktime/index.vue'), 'utf8')

  it('表格接入字段注册表并保留自定义标记渲染', () => {
    expect(source).toContain("fetchEntityMeta('inspection_task')")
    expect(source).toContain('mergeFieldMeta')
    expect(source).toContain("type: 'custom'")
    expect(source).toContain('missing_phases')
  })

  it('四类图表与导出入口齐备', () => {
    for (const marker of [
      '客户工时（Top20 + 其他）',   // 客户横向堆叠条
      '月度分布与阶段占比',          // 季度分布 + 阶段占比条
      '任务级甘特',                 // 甘特
      '任务明细',                   // 明细表
      'exportWorktime',             // 双 sheet 导出
      'useEcharts',
    ]) {
      expect(source).toContain(marker)
    }
    expect(source).toContain('GANTT_LIMIT = 200')
  })
})
