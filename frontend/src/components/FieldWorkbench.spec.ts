import { mount, flushPromises } from '@vue/test-utils'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import ElementPlus from 'element-plus'
import FieldWorkbench from './FieldWorkbench.vue'
import request from '@/utils/request'
vi.mock('@/utils/request', () => ({ default: vi.fn() }))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ hasPerm: () => true, user: { id: 1, role: 'op' } }) }))
const effort = { period: '2026-09', person_days: 1, task_person_days: 2 }
const item = (id: number, next: string | null, started = true) => ({ kind: 'task', id, title: `任务${id}`, status: '执行中', actual_start: '', assignee_id: 1,
  execution: { source: 'personal', id: started ? id : 0, version: 0, visit_no: 1, work_mode: 'onsite', next_action: next, can_upload: started,
    can_submit: started, can_new_visit: false, quality: 'open', person_days: null,
    phases: [{code: 'depart', label: '出发', applicable: true, time: ''}, {code: 'arrive', label: '到达现场', applicable: true, time: ''}] } })
const response = (entries: ReturnType<typeof item>[] = []) => ({ entries, total: entries.length, all_total: entries.length, page: 1,
  counts: {ready: entries.length, future: 0}, personal_effort: effort })
const render = () => mount(FieldWorkbench, { global: { plugins: [ElementPlus], stubs: { TaskMaterials: true, TicketMaterials: true } } })
describe('workbench unified clock', () => {
  beforeEach(() => vi.mocked(request).mockReset())
  it('keeps empty state compact and sends effort to its existing overview', async () => {
    vi.mocked(request).mockResolvedValue(response())
    const w = render(); await flushPromises()
    expect(w.get('.compact-empty').text()).toContain('当前范围暂无任务')
    expect(w.find('.el-empty').exists()).toBe(false)
    expect(w.emitted('effort-loaded')?.[0]).toEqual([effort])
    w.unmount()
  })
  it('mounts the real clock: first punch visible without expansion, reload exposes the next stage and materials', async () => {
    const initial = item(1, 'depart', false), arrived = item(1, 'arrive')
    let started = false
    vi.mocked(request).mockImplementation(async config => {
      if (!config) return undefined as never
      if (config.method === 'POST') { started = true; return arrived.execution as never }
      return response([started ? arrived : initial, item(2, null)]) as never
    })
    const w = render(); await flushPromises()
    expect(w.findAll('.field-card')).toHaveLength(2)
    const punch = w.findAll('button').find(b => b.text() === '出发打卡')!
    expect(punch).toBeTruthy()
    await punch.trigger('click'); await flushPromises()
    expect(vi.mocked(request).mock.calls.some(([c]) => c?.url === '/api/task-schedule/1/execution' && c.data.phase === 'depart')).toBe(true)
    expect(w.text()).toContain('到达现场')
    expect(w.findAll('.field-card')[1]!.text()).toContain('配置 / 报告提交')
    expect(w.text()).not.toContain('展开本页其余任务')
    w.unmount()
  })
  it('requests server-side future filtering instead of hiding first punches in the current page', async () => {
    vi.mocked(request).mockResolvedValue({...response(), all_total: 15, counts: {future: 15}})
    const w = render(); await flushPromises()
    await w.findAll('button').find(b => b.text().startsWith('可出发任务'))!.trigger('click'); await flushPromises()
    expect(vi.mocked(request).mock.calls.at(-1)?.[0].params).toEqual({page: 1, view: 'future'})
    w.unmount()
  })
  it('shows request failure and clears stale effort', async () => {
    vi.mocked(request).mockResolvedValueOnce(response()).mockRejectedValueOnce(new Error('刷新失败'))
    const w = render(); await flushPromises()
    await w.get('header button').trigger('click'); await flushPromises()
    expect(w.emitted('effort-loaded')?.at(-1)).toEqual([null])
    expect(w.text()).toContain('刷新失败')
    w.unmount()
  })
})
