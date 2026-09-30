import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/utils/request', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/api/taskSchedule', () => ({ punchTaskPhase: vi.fn(), fetchPhaseHistory: vi.fn() }))

import { punchTaskPhase } from '@/api/taskSchedule'
import { useUiStore } from '@/stores/ui'
import { useUserStore } from '@/stores/user'
import TaskTimeline from '../TaskTimeline.vue'

const punchMock = vi.mocked(punchTaskPhase)

const stubs = {
  'el-empty': true,
  'el-pagination': true,
  'el-dialog': true,
  'el-input': { props: ['modelValue'], emits: ['update:modelValue'], template: '<input class="reason-stub" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />' },
  'el-button': {
    emits: ['click'],
    template: '<button class="btn-stub" @click="$emit(\'click\')"><slot /></button>',
  },
  'el-date-picker': {
    props: ['modelValue', 'size'],
    emits: ['update:modelValue'],
    template: '<input class="picker-stub" :value="modelValue"'
      + ' @input="$emit(\'update:modelValue\', $event.target.value)" />',
  },
}

function makeTask(overrides: Record<string, unknown> = {}) {
  return {
    id: 9,
    next_action: 'depart',
    title: '阶段任务',
    departed_at: '',
    arrived_at: '',
    actual_start: '2026-09-10 09:00',
    field_ended_at: '',
    returned_at: '',
    actual_effort: 0.5,
    segments: {
      travel_out_seconds: null, travel_out_text: '',
      wait_seconds: null, wait_text: '',
      work_seconds: null, work_text: '',
      travel_back_seconds: null, travel_back_text: '',
      total_seconds: 7200, total_text: '2小时',
    },
    missing_phases: ['出发', '到达现场', '现场结束', '返程结束'],
    ...overrides,
  } as never
}

function mountTimeline(task: unknown, permissions: string[] = ['task:schedule']) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useUserStore().user = {
    id: 1, username: 'eng', role: 'operator', roles: ['operator'], permissions, is_supervisor: true,
  } as never
  return mount(TaskTimeline, {
    props: { task: task as never },
    global: { plugins: [pinia], stubs },
  })
}

function buttonOf(wrapper: ReturnType<typeof mountTimeline>, nodeIndex: number, text: string) {
  const node = wrapper.findAll('.tl-node')[nodeIndex]
  return node.findAll('button').find((b) => b.text() === text)
}

describe('TaskTimeline', () => {
  beforeEach(() => {
    punchMock.mockReset()
  })

  it('渲染五个节点、分段汇总与待补提示', () => {
    const wrapper = mountTimeline(makeTask())
    expect(wrapper.findAll('.tl-label').map((n) => n.text())).toEqual(
      ['出发', '到达现场', '开始实施', '现场结束', '返程结束'])
    expect(wrapper.text()).toContain('总跨度 2小时')
    expect(wrapper.text()).toContain('0.5 人天')
    expect(wrapper.text()).toContain('待补阶段：出发、到达现场、现场结束、返程结束')
  })

  it('历史时间线只保留受控补录，正常打卡使用共用打卡组件', () => {
    const wrapper = mountTimeline(makeTask())
    expect(wrapper.findAll('button').some(button => button.text() === '现在')).toBe(false)
    expect(buttonOf(wrapper, 0, '补录')).toBeDefined()
    expect(punchMock).not.toHaveBeenCalled()
  })

  it('已记录节点可修改时间后再提交', async () => {
    punchMock.mockResolvedValue({} as never)
    const wrapper = mountTimeline(makeTask({ departed_at: '2026-09-10 07:30' }))
    await buttonOf(wrapper, 0, '修改')!.trigger('click')
    await wrapper.find('.picker-stub').setValue('2026-09-10T07:00')
    await wrapper.find('.reason-stub').setValue('核对出发记录')
    await buttonOf(wrapper, 0, '确定')!.trigger('click')
    await flushPromises()
    expect(punchMock).toHaveBeenCalledWith(9, {
      phase: 'depart',
      occurred_at: '2026-09-10T07:00',
      reason: '核对出发记录',
    })
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('无 task:schedule 权限时不显示打点按钮', () => {
    const wrapper = mountTimeline(makeTask(), [])
    expect(wrapper.findAll('button')).toHaveLength(0)
    expect(wrapper.text()).toContain('未记录')
  })

  it('补录失败时提示错误且不触发刷新', async () => {
    punchMock.mockRejectedValue(new Error('阶段时间顺序不正确'))
    const wrapper = mountTimeline(makeTask())
    await buttonOf(wrapper, 0, '补录')!.trigger('click')
    await wrapper.find('.picker-stub').setValue('2026-09-10T10:00')
    await wrapper.find('.reason-stub').setValue('核对出发记录')
    await buttonOf(wrapper, 0, '确定')!.trigger('click')
    await flushPromises()
    expect(wrapper.emitted('changed')).toBeUndefined()
    expect(useUiStore().toasts.some(
      (t) => t.type === 'error' && t.message === '阶段时间顺序不正确')).toBe(true)
  })
})
