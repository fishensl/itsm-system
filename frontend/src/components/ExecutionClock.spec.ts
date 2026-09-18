import { mount, flushPromises } from '@vue/test-utils'
import { describe, it, expect, vi, beforeEach } from 'vitest'
vi.mock('@/utils/request', () => ({ default: vi.fn() }))
import request from '@/utils/request'
import ExecutionClock from './ExecutionClock.vue'

const initial = { id: 0, version: 0, visit_no: 1, work_mode: 'onsite', next_action: 'depart',
  can_new_visit: false, quality: 'open', person_days: null,
  phases: [{ code: 'depart', label: '出发', time: '', applicable: true }] }
const stubs = {
  'el-button': { props: ['disabled', 'loading'], template: '<button :disabled="disabled || loading" @click="$emit(\'click\')"><slot /></button>' },
  'el-select': { template: '<select><slot /></select>' },
  'el-option': { template: '<option />' },
  'el-input': { template: '<input />' },
}

describe('personal execution clock', () => {
  beforeEach(() => vi.mocked(request).mockReset())
  it('reuses the original request key after a network failure without advancing a phase', async () => {
    vi.mocked(request).mockRejectedValueOnce(new Error('连接中断')).mockResolvedValueOnce({} as never)
    const wrapper = mount(ExecutionClock, { props: { execution: initial, kind: 'task', entityId: 7 }, global: { stubs } })
    await wrapper.get('button').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('连接中断')
    await wrapper.get('button').trigger('click'); await flushPromises()
    const [first, second] = vi.mocked(request).mock.calls.map(call => call[0])
    expect(first.url).toBe('/api/task-schedule/7/execution')
    expect(first.data.request_key).toBe(second.data.request_key)
    expect(first.data.phase).toBe('depart')
    expect(first.data.segment_id).toBe(0)
    expect(wrapper.emitted('changed')).toHaveLength(2)
  })
  it('requires an explicit reason before creating a return visit', async () => {
    const wrapper = mount(ExecutionClock, { props: { execution: { ...initial, id: 8, version: 5, next_action: null, can_new_visit: true }, kind: 'ticket', entityId: 9 }, global: { stubs } })
    await wrapper.get('button').trigger('click')
    await wrapper.findAll('button')[0]!.trigger('click')
    expect(wrapper.text()).toContain('请填写返场实施原因')
    expect(request).not.toHaveBeenCalled()
  })
  it('does not offer a new start on an in-review object with no personal segment', () => {
    const wrapper = mount(ExecutionClock, { props: { execution: { ...initial, next_action: null }, kind: 'task', entityId: 7 }, global: { stubs } })
    expect(wrapper.find('button').exists()).toBe(false)
    expect(wrapper.find('select').exists()).toBe(false)
  })
})
