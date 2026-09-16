import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import TimingBar from '../TimingBar.vue'
import { TASK_STATUS } from '@/utils/status'

function mountBar(props: Record<string, unknown>) {
  return mount(TimingBar, { props })
}

describe('TimingBar', () => {
  it('按实际秒数比例渲染四段并显示时长与占比', () => {
    const wrapper = mountBar({
      status: TASK_STATUS.DONE,
      segments: {
        travel_out_seconds: 3600,
        wait_seconds: 1800,
        work_seconds: 27000,
        travel_back_seconds: 3600,
      },
    })
    const parts = wrapper.findAll('.timing-bar-part')
    expect(parts).toHaveLength(4)
    expect(parts.map((part) => (part.element as HTMLElement).style.flexGrow))
      .toEqual(['3600', '1800', '27000', '3600'])

    const text = wrapper.text()
    expect(text).toContain('去程 1小时')
    expect(text).toContain('等待 30分钟')
    expect(text).toContain('现场 7小时30分钟')
    expect(text).toContain('返程 1小时')
    expect(text).toContain('10.0%')
  })

  it('执行中现场段延伸到当前时间并标注进行中', () => {
    const start = new Date(Date.now() - 2 * 3600 * 1000)
    const pad = (value: number) => String(value).padStart(2, '0')
    const actualStart = `${start.getFullYear()}-${pad(start.getMonth() + 1)}-`
      + `${pad(start.getDate())} ${pad(start.getHours())}:${pad(start.getMinutes())}`

    const wrapper = mountBar({
      status: TASK_STATUS.RUNNING,
      actualStart,
      segments: { travel_out_seconds: 600, work_seconds: null },
    })
    expect(wrapper.text()).toContain('现场（进行中）')
    expect(wrapper.findAll('.timing-bar-part.is-running')).toHaveLength(1)
  })

  it('无阶段打点时用实施时间画灰色兜底条', () => {
    const wrapper = mountBar({
      status: TASK_STATUS.DONE,
      actualStart: '2026-09-15 07:06',
      actualEnd: '2026-09-15 15:50',
      segments: {},
    })
    expect(wrapper.findAll('.timing-bar-part')).toHaveLength(1)
    expect(wrapper.text()).toContain('未打点 8小时44分钟')
  })

  it('完全没有时间数据时不渲染', () => {
    const wrapper = mountBar({ segments: {}, status: TASK_STATUS.PENDING })
    expect(wrapper.find('.timing-bar').exists()).toBe(false)
  })
})
