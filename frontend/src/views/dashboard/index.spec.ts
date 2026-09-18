import { mount, flushPromises } from '@vue/test-utils'
import { describe, it, expect, vi } from 'vitest'
import Dashboard from './index.vue'
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ hasPerm: () => true }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/utils/useEcharts', () => ({ useEcharts: () => ({ render: vi.fn() }) }))
vi.mock('@/api/auth', () => ({ fetchDashboard: async () => ({ metrics: [{ label: '客户总数', value: 39 }], my_tasks: [], quick_entries: Array.from({ length: 5 }, (_, i) => ({ url: `/app/test-${i}`, title: `入口${i}` })), expiring_devices: [{ id: 1, device_name: "防火墙", remaining_days: 4 }], device_type_stats: [] }) }))
describe('dashboard sections', () => {
  it('prioritizes field work after metrics with reminders on the right and three shortcuts', async () => {
    const container = { template: '<div><slot name="header" /><slot /></div>' }
    const w = mount(Dashboard, { global: { directives: { loading: () => {} }, stubs: {
      FieldWorkbench: { template: '<section class="field-stub" />', mounted() { this.$emit('effort-loaded', { period: '2026-09', person_days: 1, task_person_days: 2 }) } },
      'el-row': container, 'el-col': container, 'el-card': container, 'el-icon': container, 'el-button': container, 'el-empty': true,
    } } })
    await flushPromises()
    const html = w.html()
    expect(html.indexOf('客户总数')).toBeLessThan(html.indexOf('我的待办'))
    expect(html.indexOf('field-stub')).toBeLessThan(html.indexOf('我的待办'))
    expect(w.get('.workbench-sidebar').text()).toContain('30 天内到期授权')
    expect(w.get('.field-slot').text()).not.toContain('30 天内到期授权')
    expect(w.findAll('.quick-item')).toHaveLength(3)
    expect(w.get('.shortcut-card').element.parentElement).toBe(w.get('.workbench-layout').element)
    expect(w.get('.planned-tasks').element.parentElement).toBe(w.get('.workbench-layout').element)
    expect(w.get('.workbench-sidebar').element.parentElement).toBe(w.get('.workbench-layout').element)
    expect(html.indexOf('field-stub')).toBeLessThan(html.indexOf('最近巡检'))
    expect(html.indexOf('最近巡检')).toBeLessThan(html.indexOf('我的工时'))
    expect(w.findAll('.field-stub')).toHaveLength(1)
    expect(w.get('.effort-details').attributes('open')).toBeUndefined()
  })
})
