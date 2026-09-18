import { mount, flushPromises } from '@vue/test-utils'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import FieldWorkbench from './FieldWorkbench.vue'
import request from '@/utils/request'
vi.mock('@/utils/request', () => ({ default: vi.fn() }))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ hasPerm: () => true, user: { id: 1, role: 'admin' } }) }))
const stubs = {
  TaskMaterials: true, TicketMaterials: true, ExecutionClock: true,
  'el-button': { emits: ['click'], template: '<button @click="$emit(\'click\')"><slot /></button>' },
  'el-pagination': true, 'el-alert': true,
}
const effort = { period: '2026-09', person_days: 1, task_person_days: 2 }
const item = (id: number, next: string | null, started = true) => ({ id, title: `任务${id}`, actual_start: '2026-09-18', assignee_id: 1, execution: { id: started ? id : 0, next_action: next } })
const render = () => mount(FieldWorkbench, { global: { stubs, directives: { loading: () => {} } } })
describe('workbench task module', () => {
  beforeEach(() => vi.mocked(request).mockReset())
  it('keeps empty state compact and sends effort to the separate overview', async () => {
    vi.mocked(request).mockResolvedValue({ items: [], total: 0, personal_effort: effort })
    const w = render(); await flushPromises()
    expect(w.get('.compact-empty').text()).toBe('暂无现场任务')
    expect(w.find('el-empty').exists()).toBe(false)
    expect(w.text()).not.toContain('本人已记录投入')
    expect(w.emitted('effort-loaded')?.[0]).toEqual([effort])
  })
  it('shows active and return stages, expands other tasks without losing upload access', async () => {
    vi.mocked(request).mockResolvedValue({ items: [item(1, 'field_end'), item(2, 'return'), item(3, null), item(4, 'depart', false)], total: 4, ticket_items: [{ ...item(5, 'return'), title: '返程工单' }] })
    const w = render(); await flushPromises()
    expect(w.findAll('.field-card')).toHaveLength(3)
    expect(w.text()).toContain('返程工单')
    expect(w.text()).not.toContain('任务3')
    await w.get('.expand-tasks').trigger('click')
    expect(w.findAll('.field-card')).toHaveLength(5)
    expect(w.text()).toContain('配置 / 报告提交')
    await w.get('.expand-tasks').trigger('click')
    expect(w.findAll('.field-card')).toHaveLength(3)
  })
  it('clears stale effort after refresh failure', async () => {
    vi.mocked(request).mockResolvedValueOnce({ items: [], total: 0, personal_effort: effort }).mockRejectedValueOnce(new Error('刷新失败'))
    const w = render(); await flushPromises()
    await w.get('header button').trigger('click'); await flushPromises()
    expect(w.emitted('effort-loaded')?.at(-1)).toEqual([null])
  })
})
