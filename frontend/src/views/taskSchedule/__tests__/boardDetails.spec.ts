import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import ElementPlus, { ElSelect } from 'element-plus'
import TaskSchedule from '../index.vue'
import request from '@/utils/request'
import { useUserStore } from '@/stores/user'
import { TASK_STATUS } from '@/utils/status'

vi.mock('@/utils/request', () => ({ default: vi.fn() }))

function task(overrides = {}) {
  return {
    id: 9, title: '防火墙升级重启', customer_id: 7, customer_name: '验收客户',
    status: TASK_STATUS.SCHEDULED, assignee_id: 1, assignee_name: '工程师', participant_user_ids: [],
    planned_start: '', planned_end: '', scheduled_start: '2026-10-08', scheduled_end: '2026-10-10',
    visit_at: '', overdue: false, ...overrides,
  }
}

async function renderBoard(view: 'engineer' | 'status', overrides = {}) {
  const row = task(overrides)
  vi.mocked(request).mockImplementation(async config => {
    if (config?.url === '/api/task-schedule') return {
      view, tasks: [row], engineers: [{ id: 1, name: '工程师' }], customers: [{ id: 7, name: '验收客户' }],
      engineer_groups: { 1: [row], __unassigned__: [] }, status_groups: { [row.status]: [row] },
      kpi: { total: 1, pending: 0, scheduled: 1, running: 0, reviewing: 0, returned: 0, done: 0, contract_review: 0, overdue: 0, est_effort: 0, act_effort: 0 },
    } as never
    if (config?.url === '/api/task-schedule/work-calendar') return {
      version: 'test', holidays: [], makeup_workdays: [], covered_years: [],
    } as never
    return { items: [] } as never
  })
  const pinia = createPinia()
  useUserStore(pinia).user = { id: 1, role: 'admin', permissions: [] } as never
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: TaskSchedule }] })
  await router.push('/')
  await router.isReady()
  const wrapper = mount({ template: '<router-view />' }, { global: { plugins: [pinia, router, ElementPlus],
    stubs: { TaskTimeline: true, ExecutionClock: true } } })
  await flushPromises()
  return wrapper
}

describe('task board customer and original dates', () => {
  beforeEach(() => {
    vi.mocked(request).mockReset()
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })))
  })
  afterEach(() => vi.unstubAllGlobals())

  it.each(['engineer', 'status'] as const)('%s shows customer before and after expansion without inventing contract dates', async view => {
    const wrapper = await renderBoard(view)
    const card = wrapper.get('.task-card')
    expect(card.get('.task-customer').text()).toBe('客户：验收客户')
    await card.get('.task-line').trigger('click')
    await flushPromises()
    expect(card.classes()).toContain('expanded')
    expect(card.get('.task-customer').text()).toBe('客户：验收客户')
    const inputs = card.findAll('.inline-schedule-date input')
    expect(inputs.map(input => (input.element as HTMLInputElement).value))
      .toEqual(['', '', '2026-10-08', '2026-10-10'])
    await card.findAll('button').find(button => button.text() === '保存')!.trigger('click')
    await flushPromises()
    expect(vi.mocked(request).mock.calls.some(([config]) => config?.method === 'PUT')).toBe(false)
    wrapper.unmount()
  })

  it('preserves partially filled dates when saving a participant change', async () => {
    const wrapper = await renderBoard('engineer', { planned_end: '2026-12-31' })
    await wrapper.get('.task-line').trigger('click')
    await flushPromises()
    const inputs = wrapper.findAll('.inline-schedule-date input')
    expect(inputs.map(input => (input.element as HTMLInputElement).value)).toEqual(['', '2026-12-31', '2026-10-08', '2026-10-10'])
    const participants = wrapper.findAllComponents(ElSelect).find(component => component.props('placeholder') === '参与人')!
    participants.vm.$emit('update:modelValue', [1])
    await flushPromises()
    await wrapper.get('.task-card').findAll('button').find(button => button.text() === '保存')!.trigger('click')
    await flushPromises()
    const update = vi.mocked(request).mock.calls.find(([config]) => config?.method === 'PUT')?.[0]
    expect(update?.url).toBe('/api/task-schedule/9')
    expect(update?.data).toEqual({ participant_user_ids: [1] })
    wrapper.unmount()
  })
})
